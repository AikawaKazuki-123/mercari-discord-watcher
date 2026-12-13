from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class SeenStateStore:
    """Persist notified Mercari item IDs per rule to prevent duplicate alerts."""

    def __init__(self, path: Path, max_seen_per_rule: int = 1000) -> None:
        self.path = path
        self.max_seen_per_rule = max_seen_per_rule
        self.data: dict[str, Any] = {"version": 1, "rules": {}}
        self.dirty = False
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("rules"), dict):
                self.data = loaded
        except (json.JSONDecodeError, OSError):
            self.data = {"version": 1, "rules": {}}

    def is_new_rule(self, rule_key: str) -> bool:
        return rule_key not in self.data["rules"]

    def ensure_rule(self, rule_key: str) -> None:
        if rule_key not in self.data["rules"]:
            self.data["rules"][rule_key] = {"seen_ids": {}}
            self.dirty = True

    def is_seen(self, rule_key: str, item_id: str) -> bool:
        rule_entry = self.data["rules"].get(rule_key)
        if not rule_entry:
            return False
        return item_id in rule_entry.get("seen_ids", {})

    def mark_seen(self, rule_key: str, item_id: str, seen_ts: int | None = None) -> None:
        self.ensure_rule(rule_key)
        seen_ids: dict[str, int] = self.data["rules"][rule_key].setdefault("seen_ids", {})
        if item_id not in seen_ids:
            seen_ids[item_id] = int(seen_ts or time.time())
            self.dirty = True

    def prune_all(self) -> None:
        for rule_entry in self.data["rules"].values():
            seen_ids: dict[str, int] = rule_entry.get("seen_ids", {})
            if len(seen_ids) > self.max_seen_per_rule:
                sorted_items = sorted(seen_ids.items(), key=lambda kv: kv[1], reverse=True)
                rule_entry["seen_ids"] = dict(sorted_items[: self.max_seen_per_rule])
                self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        self.prune_all()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self.dirty = False
