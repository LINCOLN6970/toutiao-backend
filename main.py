import asyncio
import contextlib
import json
import logging
import os
from datetime import datetime

from fastapi import FastAPI
from routers import news
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from config.db_conf import AsyncSessionLocal
from config.redis_conf import ping_redis, redis_client
from services.news_service import check_external_api_health, sync_external_news
from services.crawler_service import run_crawler_sync


logger = logging.getLogger(__name__)
ENABLE_SYNC_SCHEDULER = os.getenv("ENABLE_SYNC_SCHEDULER", "false").lower() == "true"
ENABLE_CRAWLER_SCHEDULER = os.getenv("ENABLE_CRAWLER_SCHEDULER", "false").lower() == "true"
CRAWLER_INTERVAL_SECONDS = int(os.getenv("CRAWLER_INTERVAL_SECONDS", "1800"))
CRAWLER_SOURCE = os.getenv("CRAWLER_SOURCE", "reuters_world")
CRAWLER_LIMIT = int(os.getenv("CRAWLER_LIMIT", "20"))
CRAWLER_FALLBACK_CATEGORY_ID = int(os.getenv("CRAWLER_FALLBACK_CATEGORY_ID", "15"))
SYNC_INTERVAL_SECONDS = int(os.getenv("SYNC_INTERVAL_SECONDS", "1800"))
SYNC_CATEGORY_ID = int(os.getenv("SYNC_CATEGORY_ID", "15"))

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],     # 允许的源，开发阶段允许所有源，生产环境需要指定源
    allow_credentials=True,  # 允许携带cookie
    allow_methods=["*"],     # 允许的请求方法
    allow_headers=["*"],     # 允许的请求头
)


@app.get("/")
async def root():
    return {"message": "Hello World"}


@app.get("/health")
async def health():
    mysql_ok = False
    redis_ok = await ping_redis()
    external_ok = await check_external_api_health()

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
        mysql_ok = True
    except Exception:
        mysql_ok = False

    all_ok = mysql_ok and redis_ok and external_ok
    return {
        "code": 200 if all_ok else 503,
        "message": "ok" if all_ok else "degraded",
        "data": {
            "mysql": mysql_ok,
            "redis": redis_ok,
            "externalApi": external_ok,
            "crawlerScheduler": ENABLE_CRAWLER_SCHEDULER
        },
    }


async def _scheduler_loop():
    while True:
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)
        try:
            async with AsyncSessionLocal() as session:
                result = await sync_external_news(session, SYNC_CATEGORY_ID)
                await session.commit()

            await redis_client.set(
                f"news:sync:last:{SYNC_CATEGORY_ID}",
                json.dumps({
                    "trigger": "scheduler",
                    "categoryId": SYNC_CATEGORY_ID,
                    "result": result,
                    "time": datetime.now().isoformat(),
                }),
            )
            logger.info("scheduler sync done category_id=%s", SYNC_CATEGORY_ID)
        except Exception as e:
            logger.exception("scheduler sync failed: %s", e)


async def _crawler_scheduler_loop():
    while True:
        await asyncio.sleep(CRAWLER_INTERVAL_SECONDS)
        lock_key = f"lock:crawler:sync:{CRAWLER_SOURCE}"
        lock_value = datetime.now().isoformat()
        lock_acquired = False

        try:
            lock_acquired = bool(await redis_client.set(lock_key, lock_value, nx=True, ex=300))
        except Exception:
            lock_acquired = True

        if not lock_acquired:
            continue

        try:
            async with AsyncSessionLocal() as session:
                result = await run_crawler_sync(
                    db=session,
                    source=CRAWLER_SOURCE,
                    limit=CRAWLER_LIMIT,
                    fallback_category_id=CRAWLER_FALLBACK_CATEGORY_ID,
                )
                await session.commit()

            await redis_client.set(
                f"crawler:sync:last:{CRAWLER_SOURCE}",
                json.dumps({
                    "trigger": "scheduler",
                    "source": CRAWLER_SOURCE,
                    "result": result,
                    "time": datetime.now().isoformat(),
                })
            )
        except Exception as e:
            logger.exception("crawler scheduler failed: %s", e)
        finally:
            if lock_acquired:
                try:
                    await redis_client.eval(
                        "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",
                        1,
                        lock_key,
                        lock_value,
                    )
                except Exception:
                    pass




@app.on_event("startup")
async def startup_scheduler():
    if ENABLE_SYNC_SCHEDULER:
        app.state.sync_scheduler_task = asyncio.create_task(_scheduler_loop())
        logger.info("sync scheduler enabled interval=%s", SYNC_INTERVAL_SECONDS)
    if ENABLE_CRAWLER_SCHEDULER:
        app.state.crawler_scheduler_task = asyncio.create_task(_crawler_scheduler_loop())
        logger.info(
            "crawler scheduler enabled interval=%s source=%s limit=%s",
            CRAWLER_INTERVAL_SECONDS,
            CRAWLER_SOURCE,
            CRAWLER_LIMIT,
        )


@app.on_event("shutdown")
async def shutdown_scheduler():
    task = getattr(app.state, "sync_scheduler_task", None)
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    crawler_task = getattr(app.state, "crawler_scheduler_task", None)
    if crawler_task:
        crawler_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await crawler_task

# 挂载路由/注册路由
app.include_router(news.router)

