import json
import os
import subprocess
import sys
import urllib.request

import pytest
from fastapi.testclient import TestClient

from conftest import FakeKeychain

from locai_server.app import create_app

KEY = {"Authorization": "Bearer test-key"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app("test-key", tmp_path, keychain=FakeKeychain()))


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "test-key"}])
def test_every_path_needs_the_key(client, headers):
    for path in ("/api/health", "/api/hardware", "/no-such-path"):
        assert client.get(path, headers=headers).status_code == 401


def test_health(client):
    assert client.get("/api/health", headers=KEY).json() == {"status": "ok"}


def test_only_the_window_origin_passes_cors(client):
    ask = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    ok = client.options("/api/health", headers={"Origin": "tauri://localhost", **ask})
    assert ok.headers["access-control-allow-origin"] == "tauri://localhost"
    bad = client.options("/api/health", headers={"Origin": "https://example.com", **ask})
    assert "access-control-allow-origin" not in bad.headers


def test_empty_key_is_refused(tmp_path):
    with pytest.raises(ValueError):
        create_app("", tmp_path, keychain=FakeKeychain())


def test_process_reports_port_and_stops_with_parent(tmp_path):
    process = subprocess.Popen(
        [sys.executable, "-m", "locai_server", "--data-dir", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env={**os.environ, "LOCAI_TOKEN": "test-key"},
    )
    try:
        port = json.loads(process.stdout.readline())["port"]
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/health", headers=KEY)
        assert urllib.request.urlopen(request, timeout=10).status == 200
        process.stdin.close()
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.stdout.close()
