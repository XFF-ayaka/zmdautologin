"""运行状态记录（state/status.json），供 status 命令与外部查看。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STATE_DIR = Path(__file__).resolve().parent.parent / "state"
STATUS_PATH = STATE_DIR / "status.json"


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class StatusStore:
    def __init__(self, path: Path | None = None):
        self.path = path or STATUS_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data: dict = {
            "state": "starting",
            "pid": os.getpid(),
            "started_at": now_str(),
            "scheduled_start_at": None,
            "current_account": None,
            "phase": None,
            "cycle": 0,
            "message": "",
            "accounts": {},
        }

    def update(self, **kwargs) -> None:
        self.data.update(kwargs)
        self.data["updated_at"] = now_str()
        self._flush()

    def account_result(self, name: str, phone_masked: str, ok: bool, message: str) -> None:
        rec = self.data["accounts"].setdefault(
            name, {"phone": phone_masked, "runs": 0, "success": 0, "failed": 0})
        rec["runs"] += 1
        rec["success" if ok else "failed"] += 1
        rec["last_result"] = "ok" if ok else "failed"
        rec["last_message"] = message
        rec["last_run_at"] = now_str()
        self._flush()

    def _flush(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def read(path: Path | None = None) -> dict | None:
        p = path or STATUS_PATH
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
