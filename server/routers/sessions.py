# server/routers/sessions.py
import os
import shutil
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session

from ..deps import get_db, get_current_user
from ..models import User, SessionModel, Message, SessionDocument
from ..schemas import SessionOut, MessageOut, SessionCreateIn
from config import logger

router = APIRouter(prefix="/api/sessions", tags=["sessions"])

def _own_session(db: Session, sid: str, user: User) -> SessionModel:
    """取会话并校验归属，防止越权访问别人的会话。"""
    s = db.query(SessionModel).filter_by(id=sid, user_id=user.id).first()
    if not s:
        raise HTTPException(404, "会话不存在或不属于你")
    return s

@router.get("", response_model=list[SessionOut])
def list_sessions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = (db.query(SessionModel)
              .filter_by(user_id=user.id)
              .order_by(SessionModel.updated_at.desc())
              .all())
    return rows

@router.post("", response_model=SessionOut)
def create_session(body: SessionCreateIn,
                   user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    s = SessionModel(id=uuid.uuid4().hex, user_id=user.id, title=body.title or "新会话")
    db.add(s); db.commit(); db.refresh(s)
    return s

@router.delete("/{sid}")
def delete_session(sid: str,
                   user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    s = _own_session(db, sid, user)
    db.delete(s); db.commit()
    # 同步清掉内存里的 MemoryManager（如果 AppContext 里有缓存）
    from ..main import APP_CTX
    APP_CTX.sessions.pop(f"user_{user.id}:{sid}", None)
    # 级联清理会话级知识库（内存缓存 + 磁盘索引 + 上传文件）
    uid = f"user_{user.id}"
    APP_CTX.session_kbs.pop(f"{uid}:{sid}", None)
    for base in (os.path.join("knowledge_base", uid, sid),
                 os.path.join("uploads", uid, "sessions", sid)):
        if os.path.isdir(base):
            shutil.rmtree(base, ignore_errors=True)
    return {"ok": True}

@router.get("/{sid}/messages", response_model=list[MessageOut])
def get_messages(sid: str,
                 user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    _own_session(db, sid, user)
    rows = (db.query(Message)
              .filter_by(session_id=sid)
              .order_by(Message.created_at.asc())
              .all())
    return rows

@router.patch("/{sid}")
def rename_session(sid: str, body: SessionCreateIn,
                   user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    s = _own_session(db, sid, user)
    if body.title: s.title = body.title
    db.commit()
    return {"ok": True}


# ---------------- 会话级文档 ----------------
ALLOWED_EXTS = {".txt", ".md"}

# 同一会话并发上传时串行建索引，防止 FAISS 写坏
_kb_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

def _kb_lock(sid: str) -> threading.Lock:
    with _locks_guard:
        if sid not in _kb_locks:
            _kb_locks[sid] = threading.Lock()
        return _kb_locks[sid]


@router.post("/{sid}/documents")
def upload_session_document(
    sid: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """上传文档到会话级知识库。def 而非 async def：建索引是阻塞操作，交给线程池。"""
    _own_session(db, sid, user)

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(400, f"只支持 {ALLOWED_EXTS} 格式")

    uid = f"user_{user.id}"
    save_dir = os.path.join("uploads", uid, "sessions", sid)
    os.makedirs(save_dir, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"   # 原始文件名只存数据库，避免路径问题
    save_path = os.path.join(save_dir, safe_name)
    with open(save_path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    size = os.path.getsize(save_path)

    doc = SessionDocument(
        session_id=sid, user_id=user.id,
        filename=file.filename, filepath=save_path,
        size=size, status="pending",
    )
    db.add(doc); db.commit(); db.refresh(doc)

    from ..main import APP_CTX
    try:
        with _kb_lock(sid):
            kb = APP_CTX.get_session_kb(uid, sid)
            n_chunks = kb.add_file(save_path)
            kb.save_faiss(os.path.join("knowledge_base", uid, sid))
        doc.status = "indexed"
        db.commit()
        logger.info(f"[SessionUpload] {sid[:8]} {file.filename} → {n_chunks} 块")
    except Exception as e:
        logger.exception("会话文档索引失败")
        doc.status = "failed"
        db.commit()
        raise HTTPException(500, f"索引失败: {e}")

    return {
        "id": doc.id,
        "filename": doc.filename,
        "size": doc.size,
        "status": doc.status,
    }


@router.get("/{sid}/documents")
def list_session_documents(
    sid: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _own_session(db, sid, user)
    rows = (db.query(SessionDocument)
              .filter_by(session_id=sid)
              .order_by(SessionDocument.created_at.desc())
              .all())
    return [
        {
            "id": d.id,
            "filename": d.filename,
            "size": d.size,
            "status": d.status,
            "created_at": d.created_at.isoformat(),
        }
        for d in rows
    ]
