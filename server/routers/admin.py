# server/routers/admin.py
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..deps import get_db, get_current_admin
from ..models import User, SessionModel, Message, Document, SessionDocument

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _get_user(db: Session, uid: int) -> User:
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "用户不存在")
    return u


def _user_out(u: User, session_count: int = 0, document_count: int = 0) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "nickname": u.nickname or u.username,
        "role": u.role or "user",
        "password_hash": u.password_hash,   # 哈希不可逆，明文密码任何系统都无法展示
        "created_at": u.created_at.isoformat(),
        "session_count": session_count,
        "document_count": document_count,
    }


@router.get("/users")
def list_users(admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.id.asc()).all()
    sess_counts = dict(
        db.query(SessionModel.user_id, func.count(SessionModel.id))
          .group_by(SessionModel.user_id).all()
    )
    doc_counts = dict(
        db.query(Document.user_id, func.count(Document.id))
          .group_by(Document.user_id).all()
    )
    return [_user_out(u, sess_counts.get(u.id, 0), doc_counts.get(u.id, 0)) for u in users]


@router.get("/users/{uid}")
def user_detail(uid: int, admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    u = _get_user(db, uid)
    sc = db.query(func.count(SessionModel.id)).filter_by(user_id=uid).scalar() or 0
    dc = db.query(func.count(Document.id)).filter_by(user_id=uid).scalar() or 0
    return _user_out(u, sc, dc)


@router.get("/users/{uid}/documents")
def user_documents(uid: int, admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    _get_user(db, uid)
    rows = (db.query(Document).filter_by(user_id=uid)
              .order_by(Document.created_at.desc()).all())
    return [
        {"id": d.id, "filename": d.filename, "size": d.size,
         "status": d.status, "created_at": d.created_at.isoformat()}
        for d in rows
    ]


@router.get("/users/{uid}/sessions")
def user_sessions(uid: int, admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    _get_user(db, uid)
    rows = (db.query(SessionModel).filter_by(user_id=uid)
              .order_by(SessionModel.updated_at.desc()).all())
    sids = [s.id for s in rows]
    msg_counts = dict(
        db.query(Message.session_id, func.count(Message.id))
          .filter(Message.session_id.in_(sids))
          .group_by(Message.session_id).all()
    ) if sids else {}
    return [
        {"id": s.id, "title": s.title,
         "created_at": s.created_at.isoformat(),
         "updated_at": s.updated_at.isoformat(),
         "message_count": msg_counts.get(s.id, 0)}
        for s in rows
    ]


def _own_session_of(db: Session, uid: int, sid: str) -> SessionModel:
    s = db.query(SessionModel).filter_by(id=sid, user_id=uid).first()
    if not s:
        raise HTTPException(404, "会话不存在或不属于该用户")
    return s


@router.get("/users/{uid}/sessions/{sid}/messages")
def session_messages(uid: int, sid: str,
                     admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    _own_session_of(db, uid, sid)
    rows = (db.query(Message).filter_by(session_id=sid)
              .order_by(Message.created_at.asc()).all())
    return [
        {"role": m.role, "content": m.content, "steps": m.steps,
         "tool_calls": m.tool_calls, "created_at": m.created_at.isoformat()}
        for m in rows
    ]


@router.get("/users/{uid}/sessions/{sid}/documents")
def session_documents(uid: int, sid: str,
                      admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    _own_session_of(db, uid, sid)
    rows = (db.query(SessionDocument).filter_by(session_id=sid)
              .order_by(SessionDocument.created_at.desc()).all())
    return [
        {"id": d.id, "filename": d.filename, "size": d.size,
         "status": d.status, "created_at": d.created_at.isoformat()}
        for d in rows
    ]
