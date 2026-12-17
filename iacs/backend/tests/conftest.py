"""Тесты работают с отдельной БД PostgreSQL (по умолчанию iacs_test), схема пересоздаётся миграциями."""
import secrets
import os
import tempfile
from pathlib import Path

os.environ.setdefault("IACS_DATABASE_URL", "postgresql+psycopg2://iacs:iacs@localhost:5432/iacs_test")
os.environ["IACS_STORAGE_DIR"] = tempfile.mkdtemp(prefix="iacs_files_")
os.environ.setdefault("IACS_JWT_SECRET", "test-secret-test-secret-test-secret")
os.environ["IACS_ANTHROPIC_API_KEY"] = ""

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import engine  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def database():
    assert "test" in get_settings().database_url, "Тесты запускаются только на тестовой БД"
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(scope="session")
def client(database):
    from app.main import app

    with TestClient(app) as c:
        yield c


def next_inn() -> str:
    """Уникальный 9-значный ИНН (модуль может импортироваться дважды — поэтому без общего счётчика)."""
    return str(secrets.randbelow(10**8) + 4 * 10**8)


class Api:
    """Тонкая обёртка: токен + текущая организация."""

    def __init__(self, client, token, org_id=None):
        self.c, self.token, self.org_id = client, token, org_id

    def h(self):
        h = {"Authorization": f"Bearer {self.token}"}
        if self.org_id:
            h["X-Org-Id"] = str(self.org_id)
        return h

    def req(self, method, url, expect=200, **kw):
        r = self.c.request(method, "/api" + url, headers=self.h(), **kw)
        assert r.status_code == expect, f"{method} {url}: {r.status_code} {r.text[:800]}"
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def get(self, url, **kw):
        return self.req("GET", url, **kw)

    def post(self, url, json=None, **kw):
        return self.req("POST", url, json=json, **kw)

    def put(self, url, json=None, **kw):
        return self.req("PUT", url, json=json, **kw)

    def delete(self, url, **kw):
        return self.req("DELETE", url, **kw)


def login(client, email, password) -> str:
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="session")
def admin(client):
    s = get_settings()
    return Api(client, login(client, s.bootstrap_admin_email, s.bootstrap_admin_password))


@pytest.fixture
def org(admin):
    """Новая организация (покупатель, плательщик НДС, общий режим) — изолированные данные для каждого теста."""
    o = admin.post("/organizations", {"name": "ООО «Бета Трейд»", "inn": next_inn(), "vat_payer": True})
    return Api(admin.c, admin.token, o["id"]), o
