from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def make_settings(tmp_path, **overrides) -> Settings:
    return Settings(
        _env_file=None,
        brain_mode="mock",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        storage_dir=str(tmp_path / "storage"),
        llm_max_retries=1,
        **overrides,
    )


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as c:
        yield c


class Conversation:
    """Helper to drive a text-mode call."""

    def __init__(self, client: TestClient, **create) -> None:
        self.client = client
        r = client.post("/api/calls", json=create)
        assert r.status_code == 201, r.text
        body = r.json()
        self.id = body["call_id"]
        self.greeting = body["greeting"]
        self.lead_id = body["lead_id"]
        self.last: dict = {}

    def say(self, text: str, **kw) -> dict:
        r = self.client.post(f"/api/calls/{self.id}/turns", json={"text": text, **kw})
        assert r.status_code == 200, r.text
        self.last = r.json()
        return self.last

    def silence(self) -> dict:
        r = self.client.post(f"/api/calls/{self.id}/silence")
        assert r.status_code == 200, r.text
        return r.json()

    def end(self, reason: str = "hangup") -> dict:
        r = self.client.post(f"/api/calls/{self.id}/end", json={"reason": reason})
        assert r.status_code == 200, r.text
        return r.json()

    def detail(self, wait_for_summary: bool = False) -> dict:
        for _ in range(50):
            d = self.client.get(f"/api/calls/{self.id}").json()
            if not wait_for_summary or d["summary"]:
                return d
            time.sleep(0.02)
        return d


@pytest.fixture
def conv(client):
    def _make(**create) -> Conversation:
        return Conversation(client, **create)

    return _make
