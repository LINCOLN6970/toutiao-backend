# Agents

## Cursor Cloud specific instructions

### Overview

This is a **Python FastAPI backend** for a news aggregation app (Toutiao). It exposes REST API endpoints for news categories, paginated news lists, and article details with view tracking. There are no automated tests in this repository.

### Services

| Service | Purpose |
|---------|---------|
| **FastAPI app** | Main backend API server |
| **MySQL 8.0** | Primary data store (`news_app` database) |

### Running the App

```
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### Key Gotchas

- **MySQL must be started manually** in this environment. The dpkg post-install scripts fail in the container, so start mysqld directly:
  ```
  sudo mkdir -p /var/run/mysqld && sudo chown mysql:mysql /var/run/mysqld
  sudo mysqld --user=mysql --datadir=/var/lib/mysql &
  sleep 3
  sudo chmod 755 /var/run/mysqld
  ```
- **MySQL credentials are hardcoded** in `config/db_conf.py`: `root:123456@localhost:3306/news_app`. No `.env` file is used.
- **Database and tables must exist** before the app can serve data. Create the database with:
  ```
  mysql -u root -p123456 -e "CREATE DATABASE IF NOT EXISTS news_app CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
  ```
  Then create tables via SQLAlchemy:
  ```python
  python3 -c "
  import asyncio
  from sqlalchemy.ext.asyncio import create_async_engine
  from models.news import Base
  engine = create_async_engine('mysql+aiomysql://root:123456@localhost:3306/news_app?charset=utf8mb4')
  async def init():
      async with engine.begin() as conn:
          await conn.run_sync(Base.metadata.create_all)
      await engine.dispose()
  asyncio.run(init())
  "
  ```
- **`scripts/init_db.py` is empty** — it does not initialize the database.
- **No automated tests** exist in the repository. Verify the app by hitting API endpoints (`/`, `/api/news/categories`, `/api/news/list?categoryId=N`, `/api/news/detail?id=N`).
- **pip installs to user site** (`~/.local/bin`). Ensure `$HOME/.local/bin` is on `PATH`.
- **Swagger UI** is available at `/docs`.
