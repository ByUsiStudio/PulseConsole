from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .security import new_token, token_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id            TEXT PRIMARY KEY,
    token_hash    TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    hostname      TEXT,
    os            TEXT,
    arch          TEXT,
    agent_version TEXT,
    created       REAL NOT NULL,
    last_seen     REAL,
    last_metrics  TEXT,
    volume_level  INTEGER,
    volume_muted  INTEGER
);

CREATE TABLE IF NOT EXISTS metrics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   TEXT NOT NULL,
    ts          REAL NOT NULL,
    cpu         REAL,
    mem_used    INTEGER,
    mem_total   INTEGER,
    disk_used   INTEGER,
    disk_total  INTEGER,
    uptime      INTEGER,
    load1       REAL
);

CREATE INDEX IF NOT EXISTS idx_metrics_device_ts ON metrics(device_id, ts);

CREATE TABLE IF NOT EXISTS commands (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id  TEXT NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    status     TEXT NOT NULL,
    created    REAL NOT NULL,
    delivered  REAL,
    finished   REAL,
    result     TEXT
);

CREATE INDEX IF NOT EXISTS idx_commands_device ON commands(device_id, status);

CREATE TABLE IF NOT EXISTS audit (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     REAL NOT NULL,
    ip     TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
"""


class Store:
    """SQLite 持久化。单连接 + 锁，够单机控制台用。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------- 设备 ----------------
    def enrol_device(self, name: str, hostname: str, os_name: str, arch: str, version: str) -> Dict[str, Any]:
        device_id = new_token(12)
        token = new_token(32)
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO devices (id, token_hash, name, hostname, os, arch, agent_version, created) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (device_id, token_hash(token), name, hostname, os_name, arch, version, now),
            )
            self._conn.commit()
        return {"device_id": device_id, "device_token": token}

    def device_by_token(self, token: str) -> Optional[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM devices WHERE token_hash = ?", (token_hash(token),)
            )
            return cur.fetchone()

    def device(self, device_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,))
            return cur.fetchone()

    def devices(self, offline_after: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM devices ORDER BY last_seen DESC, created DESC")
            rows = cur.fetchall()
        return [self.device_dict(row, offline_after) for row in rows]

    def device_dict(self, row: sqlite3.Row, offline_after: int = 30) -> Dict[str, Any]:
        last = row["last_seen"] or 0
        metrics: Dict[str, Any] = {}
        try:
            raw = json.loads(row["last_metrics"]) if row["last_metrics"] else {}
            if isinstance(raw, dict):
                # 上报包是 {metrics:{...}, volume:{...}}，这里取出扁平指标
                metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else raw
        except Exception:
            metrics = {}
        return {
            "id": row["id"],
            "name": row["name"],
            "hostname": row["hostname"],
            "os": row["os"],
            "arch": row["arch"],
            "agent_version": row["agent_version"],
            "created": row["created"],
            "last_seen": last,
            "online": bool(last) and (time.time() - last) <= offline_after,
            "metrics": metrics,
            "volume": {"level": row["volume_level"], "muted": bool(row["volume_muted"])},
        }

    # ---------------- 指标 ----------------
    def record_report(
        self,
        device_id: str,
        metrics: Dict[str, Any],
        volume: Dict[str, Any],
        raw: Dict[str, Any],
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO metrics (device_id, ts, cpu, mem_used, mem_total, disk_used, disk_total, uptime, load1) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    device_id,
                    now,
                    metrics.get("cpu"),
                    metrics.get("mem_used"),
                    metrics.get("mem_total"),
                    metrics.get("disk_used"),
                    metrics.get("disk_total"),
                    metrics.get("uptime"),
                    metrics.get("load1"),
                ),
            )
            self._conn.execute(
                "UPDATE devices SET last_seen = ?, last_metrics = ?, volume_level = ?, volume_muted = ? WHERE id = ?",
                (
                    now,
                    json.dumps(raw, ensure_ascii=False),
                    volume.get("level"),
                    1 if volume.get("muted") else 0,
                    device_id,
                ),
            )
            # 只保留最近 2000 条，避免库无限增长
            self._conn.execute(
                "DELETE FROM metrics WHERE device_id = ? AND id NOT IN "
                "(SELECT id FROM metrics WHERE device_id = ? ORDER BY id DESC LIMIT 2000)",
                (device_id, device_id),
            )
            self._conn.commit()

    def history(self, device_id: str, limit: int = 120) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, cpu, mem_used, mem_total, disk_used, disk_total FROM metrics "
                "WHERE device_id = ? ORDER BY id DESC LIMIT ?",
                (device_id, limit),
            )
            rows = [dict(r) for r in cur.fetchall()]
        rows.reverse()
        return rows

    # ---------------- 指令 ----------------
    def enqueue(self, device_id: str, kind: str, payload: Dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO commands (device_id, kind, payload, status, created) VALUES (?,?,?,?,?)",
                (device_id, kind, json.dumps(payload, ensure_ascii=False), "pending", time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def pending(self, device_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM commands WHERE device_id = ? AND status = 'pending' ORDER BY id LIMIT ?",
                (device_id, limit),
            )
            rows = cur.fetchall()
            now = time.time()
            for row in rows:
                self._conn.execute(
                    "UPDATE commands SET status = 'delivered', delivered = ? WHERE id = ?",
                    (now, row["id"]),
                )
            self._conn.commit()
        return [
            {"id": r["id"], "type": r["kind"], "payload": json.loads(r["payload"])} for r in rows
        ]

    def ack(self, command_id: int, ok: bool, message: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE commands SET status = ?, finished = ?, result = ? WHERE id = ?",
                ("done" if ok else "failed", time.time(), message[:400], command_id),
            )
            self._conn.commit()

    def recent_commands(self, device_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, kind, payload, status, created, finished, result FROM commands "
                "WHERE device_id = ? ORDER BY id DESC LIMIT ?",
                (device_id, limit),
            )
            return [dict(r) for r in cur.fetchall()]

    # ---------------- 审计 ----------------
    def audit(self, ip: str, action: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit (ts, ip, action, detail) VALUES (?,?,?,?)",
                (time.time(), ip, action, detail[:500]),
            )
            self._conn.execute(
                "DELETE FROM audit WHERE id NOT IN (SELECT id FROM audit ORDER BY id DESC LIMIT 1000)"
            )
            self._conn.commit()

    def recent_audit(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, ip, action, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]
