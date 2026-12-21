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
        self._migrated = False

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
        # key 是用户 openid。实测（data_v4.db 的 umo_senders 表）同一个 openid
        # 会同时出现在 GroupMessage 和 FriendMessage 上，也就是说同一个人在同一
        # 机器人下，群聊和私聊拿到的 openid 是同一个值——按人记忆可以直接跨场景用。
        # 真正会变的是「换机器人实例」：不同 AppID 下同一个 QQ 的 openid 不同。
        data.setdefault("phones", {})
        if not self._migrated:
            self._migrated = True
            if self._migrate_keys(data):
                self._write(data)
        return data

    @staticmethod
    def _migrate_keys(data: dict) -> bool:
        """把早期「以会话为 key」的凭证补上 openid 字段，升级成按人索引。

        老 key 形如 ``平台:消息类型:会话``，私聊那种最后一段正好是用户 openid；
        群会话最后一段是**群** openid，不能当人用，只能等它自然过期。
        """
        changed = False
        for key, cred in list(data["users"].items()):
            if not isinstance(cred, dict) or cred.get("openid"):
                continue
            parts = str(key).split(":")
            if len(parts) >= 3 and parts[1] == "FriendMessage":
                tail = parts[-1]
                if len(tail) >= 16:
                    cred["openid"] = tail
                    changed = True
        return changed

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
    async def get(self, user_key: str) -> dict | None:
        """按用户 openid 取凭证。

        早期版本按「会话」存（key 是 unified_msg_origin），这里顺手兼容一下：
        先按 key 直接查，查不到再扫一遍 ``openid`` 字段，老数据不用重登也能读出来。
        """
        async with self._lock:
            users = self._read()["users"]
            cred = users.get(user_key)
            if cred is None:
                for item in users.values():
                    if isinstance(item, dict) and str(item.get("openid") or "") == user_key:
                        cred = item
                        break
        if not isinstance(cred, dict):
            return None
        if not cred.get("token") or not cred.get("user_id"):
            return None
        return cred

    async def put(self, user_key: str, user_id: int | str, token: str,
                  name: str = "", phone: str = "") -> dict:
        """写凭证。``user_key`` 就是用户 openid——登录态属于人，不属于会话。"""
        cred = {
            "user_id": int(user_id),
            "token": token,
            "name": name or "",
            "phone": phone or "",
            "openid": str(user_key or ""),
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        async with self._lock:
            data = self._read()
            data["users"][user_key] = cred
            self._write(data)
        return cred

    async def drop(self, user_key: str) -> bool:
        """删这个人的凭证：直接命中 key，以及老格式里 openid 字段匹配的那些。"""
        async with self._lock:
            data = self._read()
            existed = data["users"].pop(user_key, None) is not None
            victims = [
                k
                for k, c in data["users"].items()
                if isinstance(c, dict) and str(c.get("openid") or "") == user_key
            ]
            for k in victims:
                data["users"].pop(k, None)
                existed = True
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
        if not sender_id or not phone:
            return
        async with self._lock:
            data = self._read()
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            data["phones"][sender_id] = {"phone": phone, "saved_at": now}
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
            if existed:
                self._write(data)
        return existed
