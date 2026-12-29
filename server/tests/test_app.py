import json
import os
import subprocess
import sys
import urllib.request

import keyring
import keyring.errors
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


def start_server(data_dir):
    env = {**os.environ, "LOCAI_TOKEN": "k"}
    command = [sys.executable, "-m", "locai_server", "--data-dir", str(data_dir)]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)


def test_second_server_for_the_same_data_does_not_start(tmp_path):
    first = start_server(tmp_path)
    assert json.loads(first.stdout.readline())["port"]
    second = start_server(tmp_path)
    assert json.loads(second.stdout.readline()) == {"error": "The app is already open"}
    assert second.wait(5) != 0
    first.stdin.close()
    assert first.wait(5) == 0
    third = start_server(tmp_path)
    assert "port" in json.loads(third.stdout.readline())
    third.stdin.close()
    third.wait(5)


def test_the_app_works_when_the_keychain_is_closed(monkeypatch):
    from locai_server.errors import AppError
    from locai_server.keychain import Keychain

    def refuse(*_):
        raise keyring.errors.KeyringLocked

    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(keyring, name, refuse)
    keychain = Keychain()
    assert keychain.get() is None
    with pytest.raises(AppError):
        keychain.set("hf_x")
    with pytest.raises(AppError):
        keychain.clear()


def test_a_damaged_database_is_named_and_kept(tmp_path):
    damaged = b"this is not a database at all" * 50
    (tmp_path / "locai.db").write_bytes(damaged)
    server = start_server(tmp_path)
    assert str(tmp_path / "locai.db") in json.loads(server.stdout.readline())["error"]
    assert server.wait(5) != 0
    assert (tmp_path / "locai.db").read_bytes() == damaged
