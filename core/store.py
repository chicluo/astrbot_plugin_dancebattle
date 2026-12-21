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
            return {"users": {}, "phones": {}}
        if not isinstance(data, dict):
            return {"users": {}, "phones": {}}
        data.setdefault("users", {})
        # phones: {sender_id: {"phone": "...", "saved_at": "..."}}
        # key 是「用户 openid」——私聊里是 user_openid，群里是 member_openid。
        # QQ 官方群消息回调只给 member_openid（按群隔离、和私聊的 user_openid 不是
        # 同一个值），所以这两套 key 天然不通，别指望群里的记录能对上私聊的。
        data.setdefault("phones", {})
        # last: {"phone": "...", "saved_at": "..."} —— 最近一次成功登录的号码。
        # 群聊里拿不到私聊的 user_openid，只能退到这一份；单人自用的 bot 够用。
        data.setdefault("last", {})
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

    async def put(self, origin: str, user_id: int | str, token: str,
                  name: str = "", phone: str = "") -> dict:
        cred = {
            "user_id": int(user_id),
            "token": token,
            "name": name or "",
            "phone": phone or "",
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

    # ---------------------------------------------------------- 手机号复用
    async def remember_phone(self, sender_id: str, phone: str) -> None:
        """记住这个人登录用过的手机号，下次只发 /战纪登录 就能复用。"""
        sender_id = str(sender_id or "").strip()
        phone = (phone or "").strip()
        if not phone:
            return
        async with self._lock:
            data = self._read()
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            if sender_id:
                data["phones"][sender_id] = {"phone": phone, "saved_at": now}
            data["last"] = {"phone": phone, "saved_at": now}
            self._write(data)

    async def get_phone(self, sender_id: str) -> str:
        sender_id = str(sender_id or "").strip()
        if not sender_id:
            return ""
        async with self._lock:
            item = self._read()["phones"].get(sender_id)
        if not isinstance(item, dict):
            return ""
        return str(item.get("phone") or "")

    async def forget_phone(self, sender_id: str) -> bool:
        sender_id = str(sender_id or "").strip()
        async with self._lock:
            data = self._read()
            existed = data["phones"].pop(sender_id, None) is not None
            had_last = data.pop("last", None) is not None
            if existed or had_last:
                data.setdefault("last", {})
                self._write(data)
        return existed

    async def get_last_phone(self) -> str:
        """最近一次成功登录的号码，给「群聊里查不到本人记录」时兜底。"""
        async with self._lock:
            item = self._read().get("last")
        if not isinstance(item, dict):
            return ""
        return str(item.get("phone") or "")
