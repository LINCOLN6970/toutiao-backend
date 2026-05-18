import json
import time
from datetime import datetime
from services.crawler_service import run_crawler_sync
from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import AsyncSession

from config.db_conf import get_db
from config.redis_conf import redis_client
from crud import news
from services.news_service import get_news, sync_external_news
# 创建 APIRouter 实例
# prefix 路由前缀（API 接口规范文档）
# tags 分组 标签
router = APIRouter(prefix="/api/news", tags=["news"])


# 接口实现流程
# 1. 模块化路由 → API 接口规范文档
# 2. 定义模型类 → 数据库表（数据库设计文档）
# 3. 在 crud 文件夹里面创建文件，封装操作数据库的方法
# 4. 在路由处理函数里面调用 crud 封装好的方法，响应结果


@router.get("/categories")
async def get_categories(skip: int = 0, limit: int = 100, db: AsyncSession = Depends(get_db)):
    # 先获取数据库里面新闻分类数据 → 先定义模型类 → 封装查询数据的方法
    categories = await news.get_categories(db, skip, limit)
    return {
        "code": 200,
        "message": "获取新闻分类成功",
        "data": categories
    }

@router.get("/list")
async def get_news_list(
    category_id: int = Query(..., alias="categoryId"),
    page: int = 1,
    page_size: int = Query(10, alias="pageSize", le=100),
    db: AsyncSession = Depends(get_db)
):
    cache_key = f"news:list:{category_id}:{page}:{page_size}"

    try:
        cached = await redis_client.get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:
        pass

    offset = (page - 1) * page_size
    news_list = await news.get_news_list(db, category_id, offset, page_size)
    total = await news.get_news_count(db, category_id)
    has_more = (offset + len(news_list)) < total

    response = {
        "code": 200,
        "message": "获取新闻列表成功",
        "data": {
            "list": news_list,
            "total": total,
            "hasMore": has_more
        }
    }

    try:
        payload = json.dumps(jsonable_encoder(response))
        await redis_client.setex(cache_key, 300, payload)
    except Exception:
        pass

    return response


@router.get("/headline")
async def get_headline_news_list(
    page: int = 1,
    page_size: int = Query(10, alias="pageSize", le=100),
    db: AsyncSession = Depends(get_db)
):
    cache_key = f"news:headline:{page}:{page_size}"

    try:
        cached = await redis_client.get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:
        pass

    offset = (page - 1) * page_size
    news_list = await news.get_latest_news_list(db, offset, page_size)
    total = await news.get_latest_news_count(db)
    has_more = (offset + len(news_list)) < total

    response = {
        "code": 200,
        "message": "获取头条聚合列表成功",
        "data": {
            "list": news_list,
            "total": total,
            "hasMore": has_more
        }
    }

    try:
        payload = json.dumps(jsonable_encoder(response))
        await redis_client.setex(cache_key, 300, payload)
    except Exception:
        pass

    return response

@router.get("/external")
def read_news():
    return get_news()


@router.get("/detail")
async def get_news_detail(news_id: int = Query(..., alias="id"), db: AsyncSession = Depends(get_db)):
    # 获取新闻详情 + 浏览量+1 + 相关新闻
    news_detail = await news.get_news_detail(db, news_id)
    if not news_detail:
        raise HTTPException(status_code=404, detail="新闻不存在")

    views_res = await news.increase_news_views(db, news_detail.id)
    if not views_res:
        raise HTTPException(status_code=404, detail="新闻不存在")

    related_news = await news.get_related_news(db, news_detail.id, news_detail.category_id)

    return {
      "code": 200,
      "message": "success",
      "data": {
        "id": news_detail.id,
        "title": news_detail.title,
        "content": news_detail.content,
        "image": news_detail.image,
        "author": news_detail.author,
        "publishTime": news_detail.publish_time,
        "categoryId": news_detail.category_id,
        "views": news_detail.views,
        "relatedNews": related_news
      }
    }

@router.post("/sync-external")
async def sync_external_news_handler(
    category_id: int = Query(..., alias="categoryId"),
    db: AsyncSession = Depends(get_db)
):
    lock_key = f"lock:news:sync:{category_id}"
    lock_value = str(time.time())
    lock_acquired = False

    try:
        lock_acquired = bool(await redis_client.set(lock_key, lock_value, nx=True, ex=120))
    except Exception:
        # Redis 异常时降级为无锁执行，不阻塞同步能力。
        lock_acquired = True

    if not lock_acquired:
        return {
            "code": 429,
            "message": "同步任务进行中，请稍后重试",
            "data": None
        }

    result = await sync_external_news(db, category_id)

    # 同步成功后，清掉该分类列表缓存（所有分页）
    try:
        keys = await redis_client.keys(f"news:list:{category_id}:*")
        if keys:
            await redis_client.delete(*keys)

        # 头条页通常是高频入口，保险起见一并失效。
        headline_keys = await redis_client.keys("news:list:1:*")
        if headline_keys:
            await redis_client.delete(*headline_keys)
        headline_mix_keys = await redis_client.keys("news:headline:*")
        if headline_mix_keys:
            await redis_client.delete(*headline_mix_keys)

        # 记录最近一次同步结果，便于接口查询与调试。
        status_key = f"news:sync:last:{category_id}"
        await redis_client.set(status_key, json.dumps(jsonable_encoder(result)))
    except Exception:
        # Redis异常不影响主流程
        pass
    finally:
        # 只释放自己持有的锁，避免误删其他实例锁。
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

    return {
        "code": 200,
        "message": "同步外部新闻成功",
        "data": result
    }


@router.get("/sync-external/status")
async def get_external_sync_status(category_id: int = Query(..., alias="categoryId")):
    key = f"news:sync:last:{category_id}"
    try:
        raw = await redis_client.get(key)
        if raw:
            return {"code": 200, "message": "ok", "data": json.loads(raw)}
    except Exception:
        pass

    return {"code": 200, "message": "ok", "data": None}

@router.post("/crawler/sync")
async def sync_crawler_news_handler(
    source: str = Query("reuters_world"),
    limit: int = Query(20, ge=1, le=100),
    category_id: int = Query(15, alias="categoryId"),
    db: AsyncSession = Depends(get_db),
):
    lock_key = f"lock:crawler:sync:{source}"
    lock_value = str(time.time())
    lock_acquired = False

    try:
        lock_acquired = bool(await redis_client.set(lock_key, lock_value, nx=True, ex=180))
    except Exception:
        # Redis挂了时降级执行，别阻塞业务
        lock_acquired = True

    if not lock_acquired:
        return {
            "code": 429,
            "message": "爬虫同步任务进行中，请稍后重试",
            "data": None
        }

    try:
        result = await run_crawler_sync(
            db=db,
            source=source,
            limit=limit,
            fallback_category_id=category_id,
        )

        # 失效涉及到的分类缓存 + 头条缓存
        changed_category_ids = {int(k) for k in result.get("categoryHits", {}).keys() if k.isdigit()}
        changed_category_ids.add(1)
        await _invalidate_list_cache(changed_category_ids)
        try:
            headline_mix_keys = await redis_client.keys("news:headline:*")
            if headline_mix_keys:
                await redis_client.delete(*headline_mix_keys)
        except Exception:
            pass

        # 记录最近一次状态；Redis 状态写入失败不应回滚已完成的数据库导入。
        try:
            await redis_client.set(
                f"crawler:sync:last:{source}",
                json.dumps(jsonable_encoder({
                    "trigger": "manual",
                    "source": source,
                    "limit": limit,
                    "categoryId": category_id,
                    "result": result,
                    "time": datetime.now().isoformat(),
                }))
            )
        except Exception:
            pass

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

    return {
        "code": 200,
        "message": "爬虫同步成功",
        "data": result
    }

async def _invalidate_list_cache(category_ids: set[int]):
    try:
        keys_to_delete = []
        for cid in category_ids:
            keys = await redis_client.keys(f"news:list:{cid}:*")
            keys_to_delete.extend(keys)
        if keys_to_delete:
            await redis_client.delete(*keys_to_delete)
    except Exception:
        # 缓存失败不影响主流程
        pass


@router.get("/crawler/sync/status")
async def get_crawler_sync_status(source: str = Query("reuters_world")):
    key = f"crawler:sync:last:{source}"
    try:
        raw = await redis_client.get(key)
        if raw:
            return {"code": 200, "message": "ok", "data": json.loads(raw)}
    except Exception:
        pass
    return {"code": 200, "message": "ok", "data": None}
