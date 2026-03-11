from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession
from models.news import Category, News
from typing import Optional


async def get_categories(db: AsyncSession, skip: int = 0, limit: int = 100):
    stmt = select(Category).offset(skip).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_news_list(db: AsyncSession, category_id: int, skip: int = 0, limit: int = 10):
    # 查询的是指定分类下的所有新闻
    stmt = (
    select(News)
    .where(News.category_id == category_id)
    .order_by(News.publish_time.desc(), News.id.desc())
    .offset(skip)
    .limit(limit)
    )   
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_news_count(db: AsyncSession, category_id: int):
    # 查询的是指定分类下的新闻数量
    stmt = select(func.count(News.id)).where(News.category_id == category_id)
    result = await db.execute(stmt)
    return result.scalar_one()  # 只能有一个结果，否则报错


async def get_latest_news_list(db: AsyncSession, skip: int = 0, limit: int = 10):
    stmt = (
        select(News)
        .order_by(News.publish_time.desc(), News.id.desc())
        .offset(skip)
        .limit(limit)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_latest_news_count(db: AsyncSession):
    stmt = select(func.count(News.id))
    result = await db.execute(stmt)
    return result.scalar_one()


async def get_news_detail(db: AsyncSession, news_id: int):
    stmt = select(News).where(News.id == news_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def increase_news_views(db: AsyncSession, news_id: int):
    stmt = update(News).where(News.id == news_id).values(views=News.views + 1)
    result = await db.execute(stmt)
    await db.flush()

    # 更新 → 检查数据库是否真的命中了数据 → 命中了返回True
    return result.rowcount > 0


async def get_related_news(db: AsyncSession, news_id: int, category_id: int, limit: int = 5):
    # order_by 排序 → 浏览量和发布时间
    stmt = select(News).where(
        News.category_id == category_id,
        News.id != news_id
    ).order_by(
        News.views.desc(),  # 默认是升序，desc 表示降序
        News.publish_time.desc()
    ).limit(limit)
    result = await db.execute(stmt)
    # return result.scalars().all()
    related_news = result.scalars().all()
    # 列表推导式 推导出新闻的核心数据，然后再 return
    return [{
        "id": news_detail.id,
        "title": news_detail.title,
        "content": news_detail.content,
        "image": news_detail.image,
        "author": news_detail.author,
        "publishTime": news_detail.publish_time,
        "categoryId": news_detail.category_id,
        "views": news_detail.views
    } for news_detail in related_news]


async def get_news_by_external_id(db: AsyncSession, external_id: str) -> Optional[News]:
    # 历史脏数据可能导致 external_id 重复；这里取最新一条避免 upsert 直接报错。
    stmt = (
        select(News)
        .where(News.external_id == external_id)
        .order_by(News.id.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_external_news(db: AsyncSession, payload: dict) -> News:
    news_obj = News(**payload)
    db.add(news_obj)
    await db.flush()  # 拿到 id，但不在这里 commit
    return news_obj


async def update_external_news(db: AsyncSession, existing_news: News, payload: dict) -> News:
    updatable_fields = [
        "title",
        "description",
        "content",
        "image",
        "author",
        "publish_time",
        "link",
        "source",
        "is_external",
        "category_id",
    ]

    for field in updatable_fields:
        if field in payload:
            setattr(existing_news, field, payload[field])

    await db.flush()  # 不 commit，交给 get_db 统一提交
    return existing_news


async def upsert_external_news(db: AsyncSession, payload: dict):
    external_id = payload.get("external_id")
    if not external_id:
        return "skipped", None

    existing_news = await get_news_by_external_id(db, external_id)

    if existing_news:
        updated_news = await update_external_news(db, existing_news, payload)
        return "updated", updated_news

    created_news = await create_external_news(db, payload)
    return "created", created_news



async def get_category_name_id_map(db: AsyncSession) -> dict[str, int]:
    stmt = select(Category)
    result = await db.execute(stmt)
    rows = result.scalars().all()
    return {row.name: row.id for row in rows}