"""Persistent state: items already seen/alerted and the rotation cursor."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import DATA_DIR


class State:
    def __init__(self, path: Path = DATA_DIR / "state.json"):
        self.path = path
        self.data = {"seen": {}, "alerted": {}, "cursor": 0, "run": 0, "stats": {}}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                pass

    # seen = looked at and rejected/accepted; alerted = sent to Telegram
    def seen(self, item_id: str) -> bool:
        return item_id in self.data["seen"]

    def mark_seen(self, item_id: str) -> None:
        self.data["seen"][item_id] = int(time.time())

    def alerted(self, key: str) -> bool:
        return key in self.data["alerted"]

    def mark_alerted(self, key: str, info: dict) -> None:
        self.data["alerted"][key] = {"t": int(time.time()), **info}

    def prune(self, ttl_days: int) -> None:
        cutoff = time.time() - ttl_days * 86400
        self.data["seen"] = {k: v for k, v in self.data["seen"].items() if v >= cutoff}
        self.data["alerted"] = {k: v for k, v in self.data["alerted"].items() if v.get("t", 0) >= cutoff}

    def bump(self, key: str, n: int = 1) -> None:
        self.data["stats"][key] = self.data["stats"].get(key, 0) + n

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        tmp.replace(self.path)
