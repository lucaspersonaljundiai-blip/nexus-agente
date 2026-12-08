from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from bot.main import app, _tokens_ip


def test_token_is_constrained_and_not_cached(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret")
    _tokens_ip.clear()
    sent = {}

    async def post(self, url, **kwargs):
        sent.update(kwargs)
        return httpx.Response(200, json={"name": "auth_tokens/temporary"}, request=httpx.Request("POST", url))

    with patch("httpx.AsyncClient.post", post):
        response = TestClient(app).get("/totem/api/gemini-token")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["token"] == "auth_tokens/temporary"
    assert "test-secret" not in response.text
    assert sent["headers"]["x-goog-api-key"] == "test-secret"
    body = sent["json"]
    assert body["uses"] == 1
    assert body["bidiGenerateContentSetup"]["model"] == "models/gemini-4-live"
    assert "totem" in body["bidiGenerateContentSetup"]["systemInstruction"]["parts"][0]["text"].lower()


def test_token_limit_and_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    _tokens_ip.clear()
    client = TestClient(app)
    assert client.get("/totem/api/gemini-token").status_code == 503
    for _ in range(29):
        client.get("/totem/api/gemini-token")
    assert client.get("/totem/api/gemini-token").status_code == 429
