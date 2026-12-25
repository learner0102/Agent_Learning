# server/main.py
import os
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .db import Base, engine
from . import models  # noqa
from .routers import auth as auth_router
from .routers import sessions as sessions_router
from .routers import chat as chat_router
from .routers import documents as documents_router
from .routers import settings as settings_router
from .routers import admin as admin_router
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent.parent))
from config import logger

# ---------- 全局模型上下文（启动时构造，只此一份）----------
APP_CTX = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global APP_CTX
    Base.metadata.create_all(bind=engine)
    _migrate_role_column()
    _seed_admin()
    logger.info("数据库表已就绪")

    # 延迟到 lifespan 里构造，避免 import 时就加载模型（uvicorn --reload 会重复触发）
    from app_core import AppContext
    logger.info("加载模型（首次约 10~30s）...")
    APP_CTX = AppContext(
        data_file=r"paper2.txt",
        data_dir=r"knowledge_base\data_test2",
        use_mcp=False,   # 服务化建议先关 MCP，稳定后再开
    )
    logger.info("模型加载完成")
    yield


def _migrate_role_column():
    """create_all 不会给已存在的表加列，这里补 users.role 的轻量迁移。"""
    from sqlalchemy import inspect, text
    cols = [c["name"] for c in inspect(engine).get_columns("users")]
    if "role" not in cols:
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE users ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'user'"
            ))
        logger.info("[Migrate] users.role 列已添加")


def _seed_admin():
    """首次启动创建默认管理员 admin/admin123（已存在则跳过）。"""
    from .db import SessionLocal
    from .auth import hash_password
    db = SessionLocal()
    try:
        if not db.query(models.User).filter_by(username="admin").first():
            db.add(models.User(
                username="admin",
                password_hash=hash_password("admin123"),
                nickname="管理员",
                role="admin",
            ))
            db.commit()
            logger.warning("[Admin] 已创建默认管理员 admin/admin123，请尽快修改密码")
    finally:
        db.close()


app = FastAPI(title="RAG Agent API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:8000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(sessions_router.router)
app.include_router(chat_router.router)
app.include_router(documents_router.router)
app.include_router(settings_router.router)
app.include_router(admin_router.router)

@app.get("/api/health")
def health():
    return {"ok": True, "model_loaded": APP_CTX is not None}
