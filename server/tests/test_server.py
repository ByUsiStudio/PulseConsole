"""服务端逻辑测试：注册、上报、指令下发、鉴权。

    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests -q
"""
from __future__ import annotations

import pytest

from app.config import DEFAULTS, Config
from app.security import hash_password
from app.server import create_app
from app.store import Store


@pytest.fixture()
def ctx(tmp_path):
    cfg = Config(tmp_path / "config.json", dict(DEFAULTS))
    cfg.set("password_hash", hash_password("test-pass-123"))
    cfg.set("enroll_token", "enroll-abc")
    cfg.set("report_interval", 10)
    store = Store(tmp_path / "pulse.db")
    app = create_app(cfg, store=store)
    app.config["TESTING"] = True
    with app.test_client() as client:
        client.cfg = cfg
        client.store = store
        yield client
    store.close()


def login(client):
    return client.post("/api/login", json={"password": "test-pass-123"})


def enrol(client, token="enroll-abc", name="办公机"):
    return client.post(
        "/api/agent/enroll",
        json={
            "enroll_token": token,
            "name": name,
            "hostname": "PC-01",
            "os": "Windows 11",
            "arch": "x86_64",
            "agent": "0.1.0",
        },
    )


def auth(token):
    return {"Authorization": "Bearer " + token}


METRICS = {
    "hostname": "PC-01",
    "os": "Windows 11",
    "metrics": {
        "cpu": 23.5,
        "mem_used": 8 * 1024 ** 3,
        "mem_total": 16 * 1024 ** 3,
        "disk_used": 200 * 1024 ** 3,
        "disk_total": 500 * 1024 ** 3,
        "uptime": 90061,
    },
    "volume": {"level": 42, "muted": False},
}


# ---------------- 鉴权 ----------------
def test_console_requires_login(ctx):
    assert ctx.get("/api/overview").status_code == 401


def test_login_rejects_bad_password(ctx):
    assert ctx.post("/api/login", json={"password": "x"}).status_code == 401


def test_login_ok(ctx):
    response = login(ctx)
    assert response.status_code == 200
    assert response.headers["Set-Cookie"].startswith("pulse_session=")


# ---------------- 注册 ----------------
def test_enrol_requires_correct_token(ctx):
    assert enrol(ctx, token="wrong").status_code == 401


def test_enrol_returns_device_token(ctx):
    data = enrol(ctx).get_json()
    assert data["ok"] is True
    assert len(data["device_token"]) > 20
    assert data["interval"] == 10


def test_report_rejects_unknown_token(ctx):
    assert ctx.post("/api/agent/report", json=METRICS, headers=auth("nope")).status_code == 401


# ---------------- 上报 ----------------
def test_report_records_metrics(ctx):
    token = enrol(ctx).get_json()["device_token"]
    response = ctx.post("/api/agent/report", json=METRICS, headers=auth(token))
    assert response.status_code == 200
    assert response.get_json()["commands"] == []

    login(ctx)
    overview = ctx.get("/api/overview").get_json()
    device = overview["devices"][0]
    assert device["name"] == "办公机"
    assert device["online"] is True
    assert device["metrics"]["cpu"] == 23.5
    assert device["volume"] == {"level": 42, "muted": False}


def test_report_stores_history(ctx):
    token = enrol(ctx).get_json()["device_token"]
    for _ in range(3):
        ctx.post("/api/agent/report", json=METRICS, headers=auth(token))
    login(ctx)
    device_id = ctx.get("/api/overview").get_json()["devices"][0]["id"]
    detail = ctx.get("/api/devices/" + device_id).get_json()
    assert len(detail["history"]) == 3
    assert detail["history"][-1]["cpu"] == 23.5


# ---------------- 指令 ----------------
def test_volume_command_delivered_on_next_report(ctx):
    token = enrol(ctx).get_json()["device_token"]
    ctx.post("/api/agent/report", json=METRICS, headers=auth(token))

    login(ctx)
    device_id = ctx.get("/api/overview").get_json()["devices"][0]["id"]
    queued = ctx.post(f"/api/devices/{device_id}/volume", json={"level": 15}).get_json()
    assert queued["ok"] is True

    commands = ctx.post("/api/agent/report", json=METRICS, headers=auth(token)).get_json()["commands"]
    assert len(commands) == 1
    assert commands[0]["type"] == "volume.set"
    assert commands[0]["payload"] == {"level": 15}

    # 指令只下发一次
    again = ctx.post("/api/agent/report", json=METRICS, headers=auth(token)).get_json()["commands"]
    assert again == []


def test_volume_command_validation(ctx):
    token = enrol(ctx).get_json()["device_token"]
    ctx.post("/api/agent/report", json=METRICS, headers=auth(token))
    login(ctx)
    device_id = ctx.get("/api/overview").get_json()["devices"][0]["id"]

    assert ctx.post(f"/api/devices/{device_id}/volume", json={"level": 500}).get_json()["ok"] is True
    assert ctx.post(f"/api/devices/{device_id}/volume", json={}).status_code == 400
    assert ctx.post("/api/devices/nope/volume", json={"level": 10}).status_code == 404


def test_mute_command_and_ack(ctx):
    token = enrol(ctx).get_json()["device_token"]
    ctx.post("/api/agent/report", json=METRICS, headers=auth(token))
    login(ctx)
    device_id = ctx.get("/api/overview").get_json()["devices"][0]["id"]

    ctx.post(f"/api/devices/{device_id}/volume", json={"muted": True})
    commands = ctx.post("/api/agent/report", json=METRICS, headers=auth(token)).get_json()["commands"]
    command_id = commands[0]["id"]

    acked = ctx.post("/api/agent/ack", json={"id": command_id, "ok": True, "message": "done"}, headers=auth(token))
    assert acked.get_json()["ok"] is True

    detail = ctx.get("/api/devices/" + device_id).get_json()
    assert detail["commands"][0]["status"] == "done"


def test_volume_requires_console_session(ctx):
    token = enrol(ctx).get_json()["device_token"]
    ctx.post("/api/agent/report", json=METRICS, headers=auth(token))
    login(ctx)
    device_id = ctx.get("/api/overview").get_json()["devices"][0]["id"]
    ctx.post("/api/logout")
    assert ctx.post(f"/api/devices/{device_id}/volume", json={"level": 10}).status_code == 401
