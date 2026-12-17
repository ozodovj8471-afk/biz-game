from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.security import create_token, hash_password, verify_password
from app.models import AuditLog, Membership, Organization, ROLE_TITLES, User

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


def me_payload(db, user: User) -> dict:
    if user.is_superadmin:
        orgs = [{"id": o.id, "name": o.name, "inn": o.inn, "role": "admin", "role_title": "Администратор системы"}
                for o in db.scalars(select(Organization).where(Organization.archived_at.is_(None)).order_by(Organization.name))]
    else:
        orgs = [{"id": m.organization.id, "name": m.organization.name, "inn": m.organization.inn, "role": m.role,
                 "role_title": ROLE_TITLES.get(m.role, m.role)}
                for m in db.scalars(select(Membership).where(Membership.user_id == user.id)) if not m.organization.archived_at]
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "is_superadmin": user.is_superadmin, "organizations": orgs}


@router.post("/login")
def login(data: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == data.email.strip().lower()))
    ok = bool(user and user.is_active and verify_password(data.password, user.password_hash))
    db.add(AuditLog(user_id=user.id if user else None, action="login" if ok else "login_failed", entity_type="user",
                    entity_id=user.id if user else None, entity_label=data.email[:200],
                    ip=request.client.host if request.client else None))
    db.commit()
    if not ok:
        raise HTTPException(401, "Неверный email или пароль")
    return {"access_token": create_token(user.id), "token_type": "bearer", "user": me_payload(db, user)}


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return me_payload(db, user)


class PasswordIn(BaseModel):
    old_password: str
    new_password: str


@router.post("/password")
def change_password(data: PasswordIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(data.old_password, user.password_hash):
        raise HTTPException(400, "Текущий пароль указан неверно")
    if len(data.new_password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")
    user.password_hash = hash_password(data.new_password)
    db.add(AuditLog(user_id=user.id, action="password_change", entity_type="user", entity_id=user.id, entity_label=user.email))
    db.commit()
    return {"ok": True}
