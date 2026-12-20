# -*- coding: utf-8 -*-
"""凭据存储。

结构（``<plugin_data>/astrbot_plugin_dancebattle/tokens.json``）::

    {"users": {"<会话标识>": {"user_id": 123, "token": "…",
                             "name": "…", "saved_at": "…"}}}

一个会话（群/私聊）一份凭据，互相不串号。文件是明文——和舞小鲸一样，
部署在共享机器上请自行确认目录权限。
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path


class Store:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._file = root / "tokens.json"
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------- 内部
    def _read(self) -> dict:
        try:
            data = json.loads(self._file.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 文件不存在或损坏都当空
            return {"users": {}}
        if not isinstance(data, dict):
            return {"users": {}}
        data.setdefault("users", {})
        return data

    def _write(self, data: dict) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再替换，避免写一半被打断留下半截 JSON
        fd, tmp = tempfile.mkstemp(dir=str(self._root), suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8", closefd=True) as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            Path(tmp).replace(self._file)
        except Exception:
            Path(tmp).unlink(missing_ok=True)
            raise

    # ---------------------------------------------------------- 对外
    async def get(self, origin: str) -> dict | None:
        async with self._lock:
            cred = self._read()["users"].get(origin)
        if not isinstance(cred, dict):
            return None
        if not cred.get("token") or not cred.get("user_id"):
            return None
        return cred

    async def put(self, origin: str, user_id: int | str, token: str, name: str = "") -> dict:
        cred = {
            "user_id": int(user_id),
            "token": token,
            "name": name or "",
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        async with self._lock:
            data = self._read()
            data["users"][origin] = cred
            self._write(data)
        return cred

    async def drop(self, origin: str) -> bool:
        async with self._lock:
            data = self._read()
            existed = data["users"].pop(origin, None) is not None
            if existed:
                self._write(data)
        return existed

    async def count(self) -> int:
        async with self._lock:
            return len(self._read()["users"])
