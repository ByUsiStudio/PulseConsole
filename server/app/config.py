from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict

APP_NAME = "PulseConsole"
APP_TITLE = "Pulse Console"

DEFAULTS: Dict[str, Any] = {
    "host": "0.0.0.0",
    "port": 25250,
    "password_hash": "",
    "enroll_token": "",
    "behind_https_proxy": False,
    "session_ttl_minutes": 720,
    "report_interval": 10,
    "offline_after": 30,
    "allowed_ips": [],
}


def data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = str(Path.home() / "Library" / "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def web_dir() -> Path:
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        return Path(frozen) / "server" / "app" / "web"
    return Path(__file__).resolve().parent / "web"


class Config:
    def __init__(self, path: Path, data: Dict[str, Any]):
        self.path = path
        self._data = data
        self._lock = threading.RLock()

    @classmethod
    def load(cls) -> "Config":
        path = data_dir() / "config.json"
        data: Dict[str, Any] = dict(DEFAULTS)
        if path.exists():
            try:
                raw = json.loads(path.read_text("utf-8"))
                if isinstance(raw, dict):
                    for key, value in raw.items():
                        if key in DEFAULTS:
                            data[key] = value
            except Exception:
                pass
        cfg = cls(path, data)
        cfg._write()
        return cfg

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                return self._data[key]
            if default is not None:
                return default
            return DEFAULTS.get(key)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._write()

    def _write(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8")
                os.replace(tmp, self.path)
            except Exception:
                pass
