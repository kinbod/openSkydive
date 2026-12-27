"""Project tokens and authentication."""

from __future__ import annotations

import hashlib
import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Project


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return "osk_" + secrets.token_urlsafe(32)


def project_for_token(session: Session, token: str) -> Project | None:
    return session.execute(select(Project).where(Project.token_hash == hash_token(token))).scalar_one_or_none()


bearer = HTTPBearer(auto_error=False)


def make_auth_dependency(get_session):
    def auth(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
        session: Session = Depends(get_session),
    ) -> Project:
        if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing project token")
        project = project_for_token(session, credentials.credentials)
        if project is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid project token")
        return project

    return auth
