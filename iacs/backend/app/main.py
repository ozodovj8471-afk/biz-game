import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import admin, auth, contracts, control, counterparties, files, operations
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.services import recheck  # noqa: F401  — отметка ЭСФ к перепроверке при изменении документов
from app.models import User

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("iacs")

app = FastAPI(title="IACS — Intelligent Accounting Control System", version="1.0.0",
              description="Контроль договоров, первичных документов, ЭСФ и платежей (Республика Узбекистан)")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, admin.router, files.router, counterparties.router, contracts.router, operations.router, control.router):
    app.include_router(r, prefix="/api")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка сервера. Подробности — в журнале сервера."})


def bootstrap() -> None:
    """Первичная настройка: законодательная база и администратор (если пользователей ещё нет)."""
    from app.seed.norms import seed_norms

    s = get_settings()
    with SessionLocal() as db:
        seed_norms(db)
        if not db.scalar(select(User).limit(1)):
            db.add(User(email=s.bootstrap_admin_email.lower(), full_name="Администратор", password_hash=hash_password(s.bootstrap_admin_password),
                        is_superadmin=True))
            log.warning("Создан администратор %s — смените пароль после первого входа", s.bootstrap_admin_email)
        db.commit()


@app.on_event("startup")
def on_startup():
    Path(get_settings().storage_dir).mkdir(parents=True, exist_ok=True)
    bootstrap()


# Собранный фронтенд (если есть) — отдаётся тем же сервером: удобно для запуска без nginx.
_static = Path(__file__).resolve().parent.parent / "static"
if _static.exists():
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = _static / path
        return FileResponse(f if path and f.is_file() else _static / "index.html")
