"""Environment configuration for the testing backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if parsed <= 0:
        raise ValueError(f"{name} must be positive")
    return parsed


@dataclass(frozen=True)
class Settings:
    database_url: str
    storage: str
    local_dir: Path
    s3_endpoint: str | None
    s3_bucket: str
    s3_access_key: str | None
    s3_secret_key: str | None
    s3_region: str
    s3_prefix: str
    max_artifact_bytes: int
    bootstrap_token: str | None
    bootstrap_project: str

    @classmethod
    def from_env(cls) -> "Settings":
        storage = (os.environ.get("OPENSKYDIVE_BACKEND_STORAGE") or "s3").strip().lower()
        if storage not in ("s3", "local"):
            raise ValueError("OPENSKYDIVE_BACKEND_STORAGE must be 's3' or 'local'")
        database_url = os.environ.get(
            "OPENSKYDIVE_BACKEND_DATABASE_URL",
            "postgresql+psycopg://openskydive:openskydive@127.0.0.1:5432/openskydive",
        )
        return cls(
            database_url=database_url,
            storage=storage,
            local_dir=Path(os.environ.get("OPENSKYDIVE_BACKEND_LOCAL_DIR", "./data/artifacts")),
            s3_endpoint=os.environ.get("OPENSKYDIVE_BACKEND_S3_ENDPOINT") or None,
            s3_bucket=os.environ.get("OPENSKYDIVE_BACKEND_S3_BUCKET") or "openskydive-artifacts",
            s3_access_key=os.environ.get("OPENSKYDIVE_BACKEND_S3_ACCESS_KEY") or None,
            s3_secret_key=os.environ.get("OPENSKYDIVE_BACKEND_S3_SECRET_KEY") or None,
            s3_region=os.environ.get("OPENSKYDIVE_BACKEND_S3_REGION") or "us-east-1",
            s3_prefix=(os.environ.get("OPENSKYDIVE_BACKEND_S3_PREFIX") or "openskydive").strip("/"),
            max_artifact_bytes=_int("OPENSKYDIVE_BACKEND_MAX_ARTIFACT_BYTES", 50 * 1024 * 1024),
            bootstrap_token=os.environ.get("OPENSKYDIVE_BACKEND_BOOTSTRAP_TOKEN") or None,
            bootstrap_project=os.environ.get("OPENSKYDIVE_BACKEND_BOOTSTRAP_PROJECT") or "default",
        )
