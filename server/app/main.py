from __future__ import annotations

import argparse
import logging
import logging.handlers
import secrets
import sys

from typing import Optional

from .config import APP_TITLE, Config, data_dir
from .security import hash_password, new_token
from .server import create_app

LOG = logging.getLogger("pulse")


def setup_logging() -> None:
    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_dir / "server.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if not getattr(sys, "frozen", False):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(console)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_TITLE} 服务端")
    parser.add_argument("--init", action="store_true", help="生成控制台口令与注册令牌后退出")
    parser.add_argument("--set-password", metavar="PWD", help="设置控制台口令")
    parser.add_argument("--rotate-token", action="store_true", help="重置注册令牌")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    args = parser.parse_args(argv)

    setup_logging()
    config = Config.load()

    if args.set_password:
        config.set("password_hash", hash_password(args.set_password))
        print("控制台口令已更新")
        return 0

    if args.rotate_token:
        token = new_token(24)
        config.set("enroll_token", token)
        print(f"新的注册令牌：{token}")
        print("在客户端执行：pulse-client enroll --server <地址> --token <令牌>")
        return 0

    if args.init:
        password = secrets.token_urlsafe(12)
        token = new_token(24)
        config.set("password_hash", hash_password(password))
        config.set("enroll_token", token)
        print("=" * 56)
        print(f"控制台口令 : {password}")
        print(f"注册令牌   : {token}")
        print(f"配置文件   : {config.path}")
        print("=" * 56)
        print("口令只显示这一次，哈希已写入配置文件。")
        return 0

    if not config.get("password_hash"):
        print("尚未初始化，请先执行：python run.py --init", file=sys.stderr)
        return 1
    if not config.get("enroll_token"):
        token = new_token(24)
        config.set("enroll_token", token)
        print(f"已自动生成注册令牌：{token}")

    if args.host:
        config.set("host", args.host)
    if args.port:
        config.set("port", args.port)

    host = str(config.get("host") or "0.0.0.0")
    port = int(config.get("port") or 25250)

    app = create_app(config)
    from waitress import serve

    LOG.info("console listening on %s:%s", host, port)
    print(f"控制台：http://127.0.0.1:{port}/")
    try:
        serve(app, host=host, port=port, threads=12, _quiet=True)
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"端口 {port} 绑定失败：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
