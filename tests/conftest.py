"""Shared pytest fixtures providing isolated per-test databases and FastAPI TestClients."""

from __future__ import annotations

import os

# Point the module-level engine at a throwaway in-memory database before the app
# is imported, so running tests never creates or touches a finances.db on disk.
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("AXIOM_ENV", "test")

from collections.abc import Callable  # noqa: E402
from pathlib import Path  # noqa: E402

import bcrypt  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

import api.auth  # noqa: E402
from api.config import build_engine_options, normalize_database_url  # noqa: E402
from api.index import app  # noqa: E402
from api.models import Base, get_db  # noqa: E402


@pytest.fixture(autouse=True)
def fast_bcrypt(monkeypatch):
    """Use the minimum bcrypt cost in tests; production keeps 12 rounds."""
    monkeypatch.setattr(
        api.auth,
        "hash_password",
        lambda plain: bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("utf-8"),
    )


POSTGRES_URL = os.getenv("AXIOM_TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def postgres_engine():
    """Shared engine for the PostgreSQL CI job, which pre-applies supabase_migrations.sql."""
    if not POSTGRES_URL:
        yield None
        return
    url = normalize_database_url(POSTGRES_URL)
    engine = create_engine(url, **build_engine_options(url))
    # No-op when the migration already created every table; fails loudly if the
    # hand-written SQL and the ORM models disagree on a table name.
    Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_engine(tmp_path: Path, postgres_engine):
    if postgres_engine is not None:
        yield postgres_engine
        tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        with postgres_engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        return

    engine = create_engine(
        f"sqlite:///{tmp_path / 'test_axiom.db'}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def db_session_factory(db_engine):
    engine = db_engine
    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def override_get_db():
        db: Session = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestingSessionLocal
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def client(db_session_factory):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def make_authed_client(db_session_factory) -> Callable[[str, str], tuple[TestClient, dict]]:
    created_clients: list[TestClient] = []

    def _factory(username: str, password: str = "StrongPass123!") -> tuple[TestClient, dict]:
        c = TestClient(app)
        created_clients.append(c)
        resp = c.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        assert resp.status_code == 201, resp.text
        return c, resp.json()

    yield _factory

    for c in created_clients:
        c.close()
