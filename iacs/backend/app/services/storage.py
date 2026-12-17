"""Файловое хранилище документов. Файлы раскладываются по организациям; имя — sha256 (неизменяемо)."""
import hashlib
import mimetypes
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import select

from app.core.config import get_settings
from app.models import StoredFile


class DuplicateFile(Exception):
    def __init__(self, existing: StoredFile):
        self.existing = existing


def save_bytes(ctx, data: bytes, filename: str, mime: str | None = None, allow_existing: bool = False) -> StoredFile:
    s = get_settings()
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"Файл больше {s.max_upload_mb} МБ")
    if not data:
        raise HTTPException(400, "Пустой файл")
    sha = hashlib.sha256(data).hexdigest()
    existing = ctx.db.scalar(select(StoredFile).where(StoredFile.organization_id == ctx.org_id, StoredFile.sha256 == sha))
    if existing:
        if allow_existing:
            return existing
        raise DuplicateFile(existing)
    ext = Path(filename).suffix.lower()[:10]
    rel = Path(f"org_{ctx.org_id}") / sha[:2] / f"{sha}{ext}"
    full = Path(s.storage_dir) / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data)
    f = StoredFile(organization_id=ctx.org_id, original_name=filename[:500],
                   mime=mime or mimetypes.guess_type(filename)[0], size=len(data), sha256=sha,
                   storage_path=str(rel), uploaded_by=ctx.user.id)
    ctx.db.add(f)
    ctx.db.flush()
    return f


async def save_upload(ctx, upload: UploadFile, allow_existing: bool = False) -> tuple[StoredFile, bytes]:
    data = await upload.read()
    return save_bytes(ctx, data, upload.filename or "file", upload.content_type, allow_existing), data


def full_path(f: StoredFile) -> Path:
    return Path(get_settings().storage_dir) / f.storage_path


def read_bytes(f: StoredFile) -> bytes:
    return full_path(f).read_bytes()
