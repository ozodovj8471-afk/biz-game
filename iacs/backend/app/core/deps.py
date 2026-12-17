from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import decode_token
from app.models import Membership, Organization, User

bearer = HTTPBearer(auto_error=False)

# Права ролей. Суперадминистратор имеет все права во всех организациях.
PERMISSIONS = {
    "read": {"chief_accountant", "accountant", "auditor", "viewer"},
    "comment": {"chief_accountant", "accountant", "auditor"},
    "write": {"chief_accountant", "accountant"},
    "verify": {"chief_accountant", "accountant"},
    "decide": {"chief_accountant", "accountant"},  # ЗЕЛЁНЫЙ/ЖЁЛТЫЙ
    "decide_critical": {"chief_accountant"},  # ОРАНЖЕВЫЙ/КРАСНЫЙ — только главный бухгалтер
    "archive": {"chief_accountant"},
    "manage_members": {"chief_accountant"},
}


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)
) -> User:
    if not creds:
        raise HTTPException(401, "Требуется авторизация")
    uid = decode_token(creds.credentials)
    user = db.get(User, uid) if uid else None
    if not user or not user.is_active:
        raise HTTPException(401, "Сессия недействительна, войдите снова")
    return user


def require_superadmin(user: User = Depends(get_current_user)) -> User:
    if not user.is_superadmin:
        raise HTTPException(403, "Только для администратора системы")
    return user


@dataclass
class OrgContext:
    db: Session
    user: User
    org: Organization
    role: str  # роль в организации или "admin"
    ip: str | None = None

    @property
    def org_id(self) -> int:
        return self.org.id

    def can(self, perm: str) -> bool:
        return self.role == "admin" or self.role in PERMISSIONS[perm]

    def require(self, perm: str) -> None:
        if not self.can(perm):
            raise HTTPException(403, f"Недостаточно прав для действия ({perm}) в организации «{self.org.name}»")

    def get(self, model, obj_id: int):
        """Загрузка объекта строго в пределах текущей организации (изоляция данных юрлиц)."""
        obj = self.db.get(model, obj_id)
        if obj is None or getattr(obj, "organization_id", None) != self.org.id:
            raise HTTPException(404, "Объект не найден в текущей организации")
        return obj


def get_org_context(
    request: Request,
    x_org_id: int | None = Header(default=None, alias="X-Org-Id"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrgContext:
    if not x_org_id:
        raise HTTPException(400, "Не выбрана организация (заголовок X-Org-Id)")
    org = db.get(Organization, x_org_id)
    if not org or org.archived_at:
        raise HTTPException(404, "Организация не найдена")
    if user.is_superadmin:
        role = "admin"
    else:
        m = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.organization_id == org.id))
        if not m:
            raise HTTPException(403, "Нет доступа к этой организации")
        role = m.role
    return OrgContext(db=db, user=user, org=org, role=role, ip=request.client.host if request.client else None)


def org_reader(ctx: OrgContext = Depends(get_org_context)) -> OrgContext:
    ctx.require("read")
    return ctx


def org_writer(ctx: OrgContext = Depends(get_org_context)) -> OrgContext:
    ctx.require("write")
    return ctx
