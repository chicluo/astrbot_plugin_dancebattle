# -*- coding: utf-8 -*-
"""业务层：把接口调用整理成给 AstrBot 渲染用的结构。

所有字段都用 ``pick()`` 宽取值——官方接口没有文档，字段名靠逆向加猜测，
宁可显示「-」也不要因为一个键改动就整条崩掉。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path

from .client import ApiError, AuthError, WdClient
from .login import LoginManager
from .render import render_profile
from .store import Store

LANG_MAP = {
    "国语": 1,
    "粤语": 2,
    "韩语": 3,
    "韩文": 3,
    "欧美": 4,
    "其它": 5,
    "其他": 5,
    "日语": 9,
}


def pick(node: dict, *keys, default=None):
    """按候选键名取第一个非空值。"""
    if not isinstance(node, dict):
        return default
    for key in keys:
        if key in node and node[key] not in (None, "", [], {}):
            return node[key]
    return default


def as_list(node) -> list:
    """把 ``data`` 字段统一成 list——它可能是数组，也可能是带 list 的对象。"""
    if isinstance(node, list):
        return node
    if isinstance(node, dict):
        for key in ("list", "records", "rows", "items", "data"):
            value = node.get(key)
            if isinstance(value, list):
                return value
    return []


def _short(text, limit: int = 18) -> str:
    text = str(text or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Service:
    def __init__(
        self,
        client: WdClient,
        store: Store,
        login: LoginManager,
        data_dir: Path,
        cooldown: int = 10,
    ) -> None:
        self._client = client
        self._store = store
        self._login = login
        self._data_dir = data_dir
        self._cooldown = max(0, int(cooldown or 0))
        self._last: dict[str, float] = {}

    # ------------------------------------------------------------ 冷却
    def _check_cooldown(self, origin: str) -> None:
        if self._cooldown <= 0:
            return
        last = self._last.get(origin, 0.0)
        left = self._cooldown - (time.time() - last)
        if left > 0:
            raise ApiError(f"慢一点，{int(left) + 1} 秒后再试")

    def _mark(self, origin: str) -> None:
        self._last[origin] = time.time()

    # ------------------------------------------------------------ 凭据
    async def cred(self, origin: str) -> dict:
        cred = await self._store.get(origin)
        if not cred:
            raise AuthError("还没登录，先私聊发 /战纪登录 <手机号>")
        return cred

    async def _call(self, origin: str, path: str, **kwargs):
        cred = await self.cred(origin)
        return await self._client.request(
            path, user_id=cred["user_id"], token=cred["token"], **kwargs
        )

    # ------------------------------------------------------------ 登录
    async def begin_login(self, origin: str, phone: str, use_captcha: bool = False):
        """返回 PNG 字节 = 还需要图形码；返回 None = 短信已发出。"""
        return await self._login.begin(origin, phone, use_captcha=use_captcha)

    async def submit_captcha(self, origin: str, code: str) -> None:
        await self._login.verify_captcha(origin, code)

    async def submit_sms(self, origin: str, code: str) -> dict:
        info = await self._login.verify_sms(origin, code)
        return await self._store.put(
            origin, info["user_id"], info["token"], info.get("name", "")
        )

    async def put_token(self, origin: str, user_id: str, token: str) -> dict:
        if not str(user_id).isdigit():
            raise ApiError("userId 应该是纯数字")
        if len(token) < 8:
            raise ApiError("token 看着不像真的")
        # 先验一次，避免把错的 token 存进去
        await self._client.request(
            "/user/musicAcademy/info", user_id=int(user_id), token=token
        )
        return await self._store.put(origin, int(user_id), token)

    async def logout(self, origin: str) -> bool:
        self._login.cancel(origin)
        return await self._store.drop(origin)

    async def status(self, origin: str) -> dict:
        cred = await self._store.get(origin)
        return {
            "logged_in": bool(cred),
            "user_id": (cred or {}).get("user_id"),
            "saved_at": (cred or {}).get("saved_at"),
            "pending_stage": self._login.pending_stage(origin),
            "total_accounts": await self._store.count(),
        }

    # ------------------------------------------------------------ 查询
    async def fetch_profile(self, origin: str) -> dict:
        self._check_cooldown(origin)
        self._mark(origin)
        cred = await self.cred(origin)
        uid = cred["user_id"]

        info: dict = {}
        try:
            data = await self._client.request(
                "/user/musicAcademy/info", user_id=uid, token=cred["token"]
            )
            node = data.get("data")
            if isinstance(node, dict):
                info = node
            elif isinstance(node, list) and node and isinstance(node[0], dict):
                info = node[0]
        except ApiError:
            info = {}

        user: dict = {}
        try:
            data = await self._client.request(
                "/user/getById",
                user_id=uid,
                token=cred["token"],
                query={"id": uid, "s": 2},
            )
            if isinstance(data.get("data"), dict):
                user = data["data"]
        except ApiError:
            user = {}

        name = pick(
            user, "DisplayName", "displayName", "nickName", "name",
            default=cred.get("name") or f"玩家{uid}",
        )
        speed_raw = pick(user, "SpeedBattle", "speedBattle", default=0)
        try:
            speed = f"{float(speed_raw) / 10:g}" if float(speed_raw) > 8 else str(speed_raw)
        except (TypeError, ValueError):
            speed = "-"
        team = pick(user, "teamName", "TeamName", "team_name", default="")
        ranking = pick(info, "ranking", "rank", "Ranking", default="-")
        level = pick(info, "level", "Level", "lv", default="-")
        city = pick(user, "CityName", "cityName", "city", default="")

        blocks = [
            {"label": "全国排名", "value": ranking},
            {"label": "等级", "value": level},
            {"label": "判定速度", "value": speed},
            {"label": "舞团", "value": _short(team or "暂无", 10)},
        ]
        footer = f"城市：{city}" if city else ""
        return {
            "name": name,
            "user_id": uid,
            "blocks": blocks,
            "footer": footer,
            "raw": {"info": info, "user": user},
        }

    async def render_profile(self, origin: str) -> Path:
        card = await self.fetch_profile(origin)
        out = self._data_dir / "tmp" / f"profile_{self._safe(origin)}.png"
        return await asyncio.to_thread(render_profile, card, out)

    async def fetch_recent(self, origin: str) -> list[dict]:
        self._check_cooldown(origin)
        self._mark(origin)
        data = await self._call(origin, "/user/musicAcademy/getPlayHistory")
        rows = as_list(data.get("data"))
        out = []
        for row in rows[:10]:
            if not isinstance(row, dict):
                continue
            out.append(
                {
                    "song": _short(
                        pick(row, "songName", "name", "songname", "SongName",
                             default="未知曲目"), 24),
                    "difficulty": pick(row, "difficulty", "diff", "level", default="-"),
                    "percentage": pick(row, "percentage", "score", "percent", default="-"),
                    "perfect": pick(row, "perfect", "Perfect", default="-"),
                    "miss": pick(row, "miss", "Miss", default="-"),
                    "time": str(pick(row, "addTime", "time", "createTime", default=""))[:16],
                }
            )
        return out

    async def fetch_top(self, origin: str, lang: str = "") -> list[dict]:
        self._check_cooldown(origin)
        self._mark(origin)
        lang_type = LANG_MAP.get(lang) if lang else None
        query = {"top": 20, "rankType": 0}
        if lang_type:
            query["langType"] = lang_type
        data = await self._call(origin, "/user/musicAcademy/userRank", query=query)
        rows = as_list(data.get("data"))
        out = []
        for i, row in enumerate(rows[:20], 1):
            if not isinstance(row, dict):
                continue
            out.append(
                {
                    "rank": i,
                    "name": _short(
                        pick(row, "displayName", "DisplayName", "name", "nickName",
                             default="匿名"), 14),
                    "value": pick(row, "score", "percentage", "totalScore",
                                  "ranking", default="-"),
                }
            )
        return out

    async def search_song(self, origin: str, key: str) -> list[dict]:
        self._check_cooldown(origin)
        self._mark(origin)
        key = (key or "").strip()
        if not key:
            raise ApiError("要给个曲名或关键词：/战纪曲目 <关键词>")
        data = await self._call(
            origin, "/song/likeKey", query={"key": key, "page": 1, "limit": 10}
        )
        rows = as_list(data.get("data"))
        if not rows:
            data = await self._call(
                origin,
                "/songCasualDance/getSongList",
                query={"key": key, "page": 1, "limit": 10},
            )
            rows = as_list(data.get("data"))
        out = []
        for row in rows[:10]:
            if not isinstance(row, dict):
                continue
            out.append(
                {
                    "id": pick(row, "songId", "id", "musicId", default="-"),
                    "name": _short(pick(row, "songName", "name", "title",
                                        default="未知曲目"), 26),
                    "singer": _short(pick(row, "singer", "artist", "singerName",
                                          default=""), 14),
                    "lang": pick(row, "langType", "languageType", default=""),
                }
            )
        return out

    async def debug(self, origin: str, path: str) -> str:
        """把任意接口的原始返回截断后回显，方便对字段。仅主控可用。"""
        self._mark(origin)
        data = await self._call(origin, path)
        text = json.dumps(data, ensure_ascii=False)
        return text[:1500]

    # ------------------------------------------------------------ 工具
    @staticmethod
    def _safe(text: str) -> str:
        return hashlib.md5((text or "").encode("utf-8")).hexdigest()[:10]
