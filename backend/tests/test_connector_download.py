import uuid

import pytest
import requests
from fastapi.testclient import TestClient

from app.auth.security import create_access_token, hash_password
from app.db.models import Organization, User
from app.main import app
from app.routers import connector
from conftest import TestingSessionLocal

client = TestClient(app)
EXE_BYTES = b"MZ" + b"\x00" * 1000


def _headers(role: str) -> dict[str, str]:
    with TestingSessionLocal() as db:
        org = Organization(name=f"Firm {uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        user = User(organization_id=org.id, email=f"{uuid.uuid4().hex}@example.com",
                    hashed_password=hash_password("Password123!"), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}


class _Resp:
    def __init__(self, status: int, json_body=None, content: bytes = b""):
        self.status_code = status
        self.ok = status < 400
        self._json = json_body
        self._content = content
        self.headers = {"Content-Length": str(len(content))} if content else {}
        self.closed = False

    def json(self):
        return self._json

    def iter_content(self, chunk_size):
        yield self._content

    def close(self):
        self.closed = True


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setenv("CONNECTOR_GITHUB_TOKEN", "ghp_test")
    monkeypatch.setenv("CONNECTOR_RELEASE_REPO", "firm/repo")
    calls = []
    release = {"assets": [{"id": 7, "name": "TallyConnectorCli.exe"}, {"id": 9, "name": "TallyConnector.exe"}]}
    state = {"release": _Resp(200, release), "asset": _Resp(200, content=EXE_BYTES)}

    def fake_get(url, headers=None, **kwargs):
        calls.append((url, headers))
        if isinstance(state.get("raise"), Exception):
            raise state["raise"]
        return state["asset"] if "/releases/assets/" in url else state["release"]

    monkeypatch.setattr(connector.requests, "get", fake_get)
    return calls, state


def test_staff_download_streams_the_gui_exe(github):
    calls, state = github
    response = client.get("/connector/download", headers=_headers("preparer"))
    assert response.status_code == 200
    assert response.content == EXE_BYTES
    assert response.headers["content-disposition"] == 'attachment; filename="TallyConnector.exe"'
    assert calls[0][0] == "https://api.github.com/repos/firm/repo/releases/tags/tally-connector"
    assert calls[1][0] == "https://api.github.com/repos/firm/repo/releases/assets/9"
    assert calls[1][1]["Authorization"] == "Bearer ghp_test"
    assert calls[1][1]["Accept"] == "application/octet-stream"
    assert state["asset"].closed


def test_client_role_cannot_download(github):
    assert client.get("/connector/download", headers=_headers("client")).status_code == 403


def test_unauthenticated_cannot_download(github):
    assert client.get("/connector/download").status_code == 401


def test_no_token_configured_says_not_set_up(github, monkeypatch):
    monkeypatch.delenv("CONNECTOR_GITHUB_TOKEN")
    response = client.get("/connector/download", headers=_headers("manager"))
    assert response.status_code == 503
    assert response.json()["detail"] == connector.DOWNLOAD_NOT_SET_UP
    assert github[0] == []


@pytest.mark.parametrize("release", [_Resp(404, {}), _Resp(200, {"assets": [{"id": 7, "name": "TallyConnectorCli.exe"}]})])
def test_missing_release_or_asset_says_not_set_up(github, release):
    github[1]["release"] = release
    response = client.get("/connector/download", headers=_headers("admin"))
    assert response.status_code == 503
    assert response.json()["detail"] == connector.DOWNLOAD_NOT_SET_UP


def test_github_unreachable_is_bad_gateway(github):
    github[1]["raise"] = requests.ConnectionError("down")
    response = client.get("/connector/download", headers=_headers("partner"))
    assert response.status_code == 502
    assert response.json()["detail"] == connector.DOWNLOAD_UNREACHABLE


def test_asset_fetch_failure_is_bad_gateway(github):
    github[1]["asset"] = _Resp(500)
    response = client.get("/connector/download", headers=_headers("partner"))
    assert response.status_code == 502
    assert github[1]["asset"].closed
