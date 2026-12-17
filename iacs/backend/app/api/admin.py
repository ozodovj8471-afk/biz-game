"""Организации, пользователи, роли, API-ключи, журнал аудита."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.common import clean, to_dict
from app.core import audit
from app.core.db import get_db, utcnow
from app.core.deps import OrgContext, get_current_user, get_org_context, require_superadmin
from app.core.security import encrypt_secret, hash_password, mask_secret
from app.models import ROLE_TITLES, ROLES, ApiCredential, AuditLog, Membership, Organization, User
from app.services.normalize import norm_inn

router = APIRouter(tags=["admin"])


class SysCtx:
    """Контекст для записей аудита вне организации."""

    def __init__(self, db, user):
        self.db, self.user, self.ip = db, user, None


class OrgIn(BaseModel):
    name: str
    inn: str
    address: str | None = None
    vat_payer: bool = True
    tax_regime: str = "general"
    bank_name: str | None = None
    bank_mfo: str | None = None
    bank_account: str | None = None
    director: str | None = None
    chief_accountant: str | None = None


@router.get("/organizations")
def list_orgs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Organization).order_by(Organization.name)
    if not user.is_superadmin:
        q = q.join(Membership, Membership.organization_id == Organization.id).where(Membership.user_id == user.id)
    return [to_dict(o) for o in db.scalars(q)]


@router.post("/organizations")
def create_org(data: OrgIn, user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    inn = norm_inn(data.inn)
    if not inn:
        raise HTTPException(400, "ИНН организации должен содержать 9 цифр (или 14 для ИП — ПИНФЛ)")
    if db.scalar(select(Organization).where(Organization.inn == inn)):
        raise HTTPException(409, "Организация с таким ИНН уже есть")
    if data.tax_regime not in ("general", "simplified_vat", "turnover"):
        raise HTTPException(400, "Неизвестный режим налогообложения")
    o = Organization(**{**clean(data.model_dump()), "inn": inn})
    db.add(o)
    db.flush()
    audit.log(SysCtx(db, user), "create", "organization", o.id, o.name, audit.snapshot(o, ["name", "inn", "tax_regime"]), org_id=o.id)
    db.commit()
    return to_dict(o)


@router.put("/organizations/{org_id}")
def update_org(org_id: int, data: OrgIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    o = db.get(Organization, org_id)
    if not o:
        raise HTTPException(404, "Организация не найдена")
    if not user.is_superadmin:
        m = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.organization_id == org_id))
        if not m or m.role != "chief_accountant":
            raise HTTPException(403, "Изменять реквизиты организации может главный бухгалтер или администратор")
    d = clean(data.model_dump())
    d["inn"] = norm_inn(d["inn"]) or o.inn
    ch = audit.apply_changes(o, d)
    if ch:
        audit.log(SysCtx(db, user), "update", "organization", o.id, o.name, ch, org_id=o.id)
    db.commit()
    return to_dict(o)


class UserIn(BaseModel):
    email: str
    full_name: str
    password: str | None = None
    is_superadmin: bool = False
    is_active: bool = True


@router.get("/users")
def list_users(user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    out = []
    for u in db.scalars(select(User).order_by(User.full_name)):
        d = to_dict(u, exclude={"password_hash"})
        d["memberships"] = [{"id": m.id, "organization_id": m.organization_id, "organization": m.organization.name, "role": m.role,
                             "role_title": ROLE_TITLES.get(m.role)} for m in u.memberships]
        out.append(d)
    return out


@router.post("/users")
def create_user(data: UserIn, user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    email = data.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Пользователь с таким email уже есть")
    if not data.password or len(data.password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")
    u = User(email=email, full_name=data.full_name, password_hash=hash_password(data.password), is_superadmin=data.is_superadmin,
             is_active=data.is_active)
    db.add(u)
    db.flush()
    audit.log(SysCtx(db, user), "create", "user", u.id, u.email, {"email": [None, u.email], "is_superadmin": [None, u.is_superadmin]}, org_id=None)
    db.commit()
    return to_dict(u, exclude={"password_hash"})


@router.put("/users/{uid}")
def update_user(uid: int, data: UserIn, user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "Пользователь не найден")
    if u.id == user.id and (not data.is_active or not data.is_superadmin):
        raise HTTPException(400, "Нельзя отключить или лишить прав самого себя")
    ch = audit.apply_changes(u, {"full_name": data.full_name, "is_superadmin": data.is_superadmin, "is_active": data.is_active,
                                 "email": data.email.strip().lower()})
    if data.password:
        if len(data.password) < 8:
            raise HTTPException(400, "Пароль должен быть не короче 8 символов")
        u.password_hash = hash_password(data.password)
        ch["password"] = ["***", "*** (изменён)"]
    if ch:
        audit.log(SysCtx(db, user), "update", "user", u.id, u.email, ch, org_id=None)
    db.commit()
    return to_dict(u, exclude={"password_hash"})


class MemberIn(BaseModel):
    user_id: int
    role: str


@router.get("/members")
def list_members(ctx: OrgContext = Depends(get_org_context)):
    ctx.require("read")
    return [{"id": m.id, "user_id": m.user_id, "email": m.user.email, "full_name": m.user.full_name, "role": m.role,
             "role_title": ROLE_TITLES.get(m.role)}
            for m in ctx.db.scalars(select(Membership).where(Membership.organization_id == ctx.org_id))]


@router.post("/members")
def add_member(data: MemberIn, ctx: OrgContext = Depends(get_org_context)):
    ctx.require("manage_members")
    if data.role not in ROLES:
        raise HTTPException(400, f"Роль должна быть одной из: {', '.join(ROLES)}")
    if not ctx.db.get(User, data.user_id):
        raise HTTPException(404, "Пользователь не найден")
    m = ctx.db.scalar(select(Membership).where(Membership.user_id == data.user_id, Membership.organization_id == ctx.org_id))
    if m:
        ch = audit.apply_changes(m, {"role": data.role})
    else:
        m = Membership(user_id=data.user_id, organization_id=ctx.org_id, role=data.role)
        ctx.db.add(m)
        ctx.db.flush()
        ch = {"role": [None, data.role]}
    audit.log(ctx, "grant", "membership", m.id, f"user #{data.user_id}", ch)
    ctx.db.commit()
    return {"ok": True}


@router.delete("/members/{mid}")
def remove_member(mid: int, ctx: OrgContext = Depends(get_org_context)):
    ctx.require("manage_members")
    m = ctx.db.get(Membership, mid)
    if not m or m.organization_id != ctx.org_id:
        raise HTTPException(404, "Не найдено")
    audit.log(ctx, "revoke", "membership", m.id, m.user.email, {"role": [m.role, None]})
    ctx.db.delete(m)
    ctx.db.commit()
    return {"ok": True}


class CredIn(BaseModel):
    provider: str
    secret: str
    label: str | None = None
    global_scope: bool = False


@router.get("/credentials")
def list_creds(ctx: OrgContext = Depends(get_org_context)):
    ctx.require("manage_members")
    q = select(ApiCredential).where((ApiCredential.organization_id == ctx.org_id) | (ApiCredential.organization_id.is_(None)))
    return [to_dict(c, exclude={"encrypted_secret"}) for c in ctx.db.scalars(q)]


@router.post("/credentials")
def add_cred(data: CredIn, ctx: OrgContext = Depends(get_org_context)):
    ctx.require("manage_members")
    if data.provider != "anthropic":
        # Didox: партнёрского доступа к API нет — ЭСФ загружаются из выгрузок Excel/JSON.
        raise HTTPException(400, "Поддерживается только ключ Anthropic (AI). Данные Didox загружаются через «Импорт»")
    if data.global_scope and not ctx.user.is_superadmin:
        raise HTTPException(403, "Глобальный ключ может добавить только администратор системы")
    org_id = None if data.global_scope else ctx.org_id
    for old in ctx.db.scalars(select(ApiCredential).where(ApiCredential.provider == data.provider, ApiCredential.organization_id.is_(org_id)
                                                          if org_id is None else ApiCredential.organization_id == org_id)):
        old.is_active = False
    c = ApiCredential(organization_id=org_id, provider=data.provider, label=data.label, encrypted_secret=encrypt_secret(data.secret.strip()),
                      masked=mask_secret(data.secret.strip()), created_by=ctx.user.id)
    ctx.db.add(c)
    ctx.db.flush()
    audit.log(ctx, "create", "api_credential", c.id, data.provider, {"masked": [None, c.masked]})
    ctx.db.commit()
    return to_dict(c, exclude={"encrypted_secret"})


@router.delete("/credentials/{cid}")
def deactivate_cred(cid: int, ctx: OrgContext = Depends(get_org_context)):
    ctx.require("manage_members")
    c = ctx.db.get(ApiCredential, cid)
    if not c or (c.organization_id not in (ctx.org_id, None)) or (c.organization_id is None and not ctx.user.is_superadmin):
        raise HTTPException(404, "Не найдено")
    c.is_active = False
    audit.log(ctx, "deactivate", "api_credential", c.id, c.provider)
    ctx.db.commit()
    return {"ok": True}


@router.get("/audit")
def audit_log(ctx: OrgContext = Depends(get_org_context), entity_type: str | None = None, entity_id: int | None = None,
              user_id: int | None = None, action: str | None = None, limit: int = Query(200, le=2000), offset: int = 0):
    ctx.require("read")
    q = select(AuditLog).where(AuditLog.organization_id == ctx.org_id)
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)
    if entity_id:
        q = q.where(AuditLog.entity_id == entity_id)
    if user_id:
        q = q.where(AuditLog.user_id == user_id)
    if action:
        q = q.where(AuditLog.action == action)
    users = {u.id: u.full_name for u in ctx.db.scalars(select(User))}
    return [{**to_dict(a), "user": users.get(a.user_id)} for a in ctx.db.scalars(q.order_by(AuditLog.id.desc()).limit(limit).offset(offset))]


@router.get("/roles")
def roles():
    return [{"role": r, "title": ROLE_TITLES[r]} for r in ROLES]


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok", "time": utcnow().isoformat()}
