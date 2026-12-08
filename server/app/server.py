from __future__ import annotations

import hmac
import logging
import os
import time
from typing import Optional

from flask import Flask, jsonify, make_response, redirect, render_template, request

from .config import Config, web_dir
from .security import RateLimiter, SessionStore, verify_password
from .store import Store

LOG = logging.getLogger("pulse.web")

COOKIE_NAME = "pulse_session"
MAX_BODY = 64 * 1024

# 服务端白名单：只有这两类指令会被下发给客户端
COMMAND_SPEC = {
    "volume.set": ("level", int, 0, 100),
    "volume.mute": ("muted", bool, None, None),
}


def create_app(config: Config, store: Optional[Store] = None) -> Flask:
    base = str(web_dir())
    app = Flask(
        __name__,
        template_folder=os.path.join(base, "templates"),
        static_folder=os.path.join(base, "static"),
    )
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY

    db = store or Store(config.path.parent / "pulse.db")
    sessions = SessionStore(ttl_minutes=int(config.get("session_ttl_minutes") or 720))
    limiter = RateLimiter()

    def client_ip() -> str:
        if config.get("behind_https_proxy"):
            forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if forwarded:
                return forwarded
        return request.remote_addr or "unknown"

    def ip_allowed(ip: str) -> bool:
        allow = config.get("allowed_ips") or []
        return not allow or ip in allow

    def authed() -> bool:
        return sessions.validate(request.cookies.get(COOKIE_NAME))

    def require_console():
        if not authed():
            return jsonify(ok=False, message="未登录或会话已过期"), 401
        return None

    def same_origin() -> bool:
        origin = request.headers.get("Origin")
        if not origin:
            return True
        return origin.split("://")[-1] == request.headers.get("Host", "")

    def agent_device():
        header = request.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not token:
            return None
        return db.device_by_token(token)

    # ---------------- 页面 ----------------
    @app.get("/")
    def index():
        if not authed():
            return redirect("/login")
        return render_template("index.html")

    @app.get("/login")
    def login_page():
        if authed():
            return redirect("/")
        return render_template("login.html")

    # ---------------- 控制台认证 ----------------
    @app.post("/api/login")
    def api_login():
        ip = client_ip()
        if not ip_allowed(ip):
            return jsonify(ok=False, message="来源地址不被允许"), 403
        if limiter.blocked(ip):
            return jsonify(ok=False, message=f"尝试次数过多，请 {limiter.retry_after(ip)} 秒后再试"), 429

        payload = request.get_json(silent=True) or {}
        if not verify_password(str(payload.get("password") or ""), str(config.get("password_hash") or "")):
            limiter.fail(ip)
            db.audit(ip, "login.failed")
            return jsonify(ok=False, message="口令错误"), 401

        limiter.reset(ip)
        token = sessions.create()
        db.audit(ip, "login.ok")
        response = make_response(jsonify(ok=True))
        response.set_cookie(
            COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            secure=bool(config.get("behind_https_proxy")),
            max_age=int(config.get("session_ttl_minutes") or 720) * 60,
            path="/",
        )
        return response

    @app.post("/api/logout")
    def api_logout():
        sessions.revoke(request.cookies.get(COOKIE_NAME))
        response = make_response(jsonify(ok=True))
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    # ---------------- 控制台接口 ----------------
    @app.get("/api/overview")
    def api_overview():
        denied = require_console()
        if denied:
            return denied
        offline_after = int(config.get("offline_after") or 30)
        devices = db.devices(offline_after)
        return jsonify(
            ok=True,
            devices=devices,
            audit=db.recent_audit(30),
            server={
                "port": config.get("port"),
                "interval": config.get("report_interval"),
                "offline_after": offline_after,
                "uptime": int(time.time() - app.config.get("started_at", time.time())),
            },
        )

    @app.get("/api/devices/<device_id>")
    def api_device(device_id: str):
        denied = require_console()
        if denied:
            return denied
        row = db.device(device_id)
        if row is None:
            return jsonify(ok=False, message="设备不存在"), 404
        offline_after = int(config.get("offline_after") or 30)
        return jsonify(
            ok=True,
            device=db.device_dict(row, offline_after),
            history=db.history(device_id),
            commands=db.recent_commands(device_id),
        )

    @app.post("/api/devices/<device_id>/volume")
    def api_volume(device_id: str):
        denied = require_console()
        if denied:
            return denied
        if not same_origin():
            return jsonify(ok=False, message="来源校验失败"), 403
        if db.device(device_id) is None:
            return jsonify(ok=False, message="设备不存在"), 404

        payload = request.get_json(silent=True) or {}
        if "level" in payload:
            try:
                level = max(0, min(100, int(payload["level"])))
            except (TypeError, ValueError):
                return jsonify(ok=False, message="音量必须是 0-100 的整数"), 400
            command_id = db.enqueue(device_id, "volume.set", {"level": level})
            db.audit(client_ip(), "volume.set", f"device={device_id} level={level}")
            return jsonify(ok=True, command_id=command_id)

        if "muted" in payload:
            muted = bool(payload["muted"])
            command_id = db.enqueue(device_id, "volume.mute", {"muted": muted})
            db.audit(client_ip(), "volume.mute", f"device={device_id} muted={muted}")
            return jsonify(ok=True, command_id=command_id)

        return jsonify(ok=False, message="缺少 level 或 muted 参数"), 400

    # ---------------- 客户端接口 ----------------
    @app.post("/api/agent/enroll")
    def agent_enroll():
        ip = client_ip()
        if not ip_allowed(ip):
            return jsonify(ok=False, message="来源地址不被允许"), 403
        if limiter.blocked(ip):
            return jsonify(ok=False, message="尝试次数过多"), 429

        payload = request.get_json(silent=True) or {}
        expected = str(config.get("enroll_token") or "")
        given = str(payload.get("enroll_token") or "")
        if not expected:
            return jsonify(ok=False, message="服务端未配置注册令牌，请先在控制台生成"), 503
        if not hmac.compare_digest(given, expected):
            limiter.fail(ip)
            db.audit(ip, "enroll.failed")
            return jsonify(ok=False, message="注册令牌无效"), 401

        name = str(payload.get("name") or "未命名设备")[:64]
        result = db.enrol_device(
            name=name,
            hostname=str(payload.get("hostname") or "")[:64],
            os_name=str(payload.get("os") or "")[:80],
            arch=str(payload.get("arch") or "")[:24],
            version=str(payload.get("agent") or "")[:24],
        )
        db.audit(ip, "enroll.ok", f"device={result['device_id']} host={payload.get('hostname')}")
        return jsonify(ok=True, **result, interval=int(config.get("report_interval") or 10))

    @app.post("/api/agent/report")
    def agent_report():
        row = agent_device()
        if row is None:
            return jsonify(ok=False, message="设备令牌无效"), 401

        payload = request.get_json(silent=True) or {}
        metrics = payload.get("metrics") or {}
        volume = payload.get("volume") or {}
        if not isinstance(metrics, dict) or not isinstance(volume, dict):
            return jsonify(ok=False, message="上报格式错误"), 400

        db.record_report(row["id"], metrics, volume, payload)
        return jsonify(
            ok=True,
            interval=int(config.get("report_interval") or 10),
            commands=db.pending(row["id"]),
        )

    @app.post("/api/agent/ack")
    def agent_ack():
        row = agent_device()
        if row is None:
            return jsonify(ok=False, message="设备令牌无效"), 401
        payload = request.get_json(silent=True) or {}
        try:
            command_id = int(payload.get("id"))
        except (TypeError, ValueError):
            return jsonify(ok=False, message="缺少指令 id"), 400
        db.ack(command_id, bool(payload.get("ok")), str(payload.get("message") or ""))
        return jsonify(ok=True)

    @app.errorhandler(404)
    def not_found(_):
        return jsonify(ok=False, message="接口不存在"), 404

    @app.errorhandler(413)
    def too_large(_):
        return jsonify(ok=False, message="请求体过大"), 413

    app.config["started_at"] = time.time()
    app.extensions["pulse"] = {"config": config, "store": db, "sessions": sessions}
    return app
