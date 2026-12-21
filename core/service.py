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
from .rating import TOP_N, song_rating, summarize
from .render import render_profile
from .render import render_rating as _render_rating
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

        # /user/musicAcademy/info → {level, userId, ranking, coin}
        # 只有等级、全国排名、金币，没有昵称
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
            elif isinstance(data.get("level"), (int, str)):
                info = data
        except ApiError:
            info = {}

        # /user/getById 不套 {code,data}，直接返回用户对象
        user: dict = {}
        try:
            data = await self._client.request(
                "/user/getById",
                user_id=uid,
                token=cred["token"],
                query={"id": uid, "s": 2},
            )
            inner = data.get("data")
            if isinstance(inner, dict):
                user = inner
            elif isinstance(data.get("wxNickName"), str) or data.get("id"):
                user = data
        except ApiError:
            user = {}

        name = pick(user, "wxNickName", "nickName", "name",
                    default=cred.get("name") or f"玩家{uid}")
        team = pick(user, "teamName", "team_name", default="")
        ranking = pick(info, "ranking", "rank", default=pick(user, "ranking", default="-"))
        level = pick(info, "level", "Level", default=pick(user, "level", default="-"))
        coin = pick(info, "coin", default=pick(user, "coin", default="-"))
        province = pick(user, "province", default="")
        city = pick(user, "city", default="")
        area = f"{province} {city}".strip()

        blocks = [
            {"label": "全国排名", "value": ranking},
            {"label": "等级", "value": level},
            {"label": "金币", "value": coin},
            {"label": "舞团", "value": _short(team or "暂无", 10)},
        ]
        footer = f"{area}" if area else ""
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

    async def fetch_rating(self, origin: str, top_n: int = TOP_N) -> dict:
        """用最近 30 次游玩推「近期战力」。

        官方没有战力值，公式是 (定数+2)×ACC；同一首歌多次游玩只取最高。
        """
        self._check_cooldown(origin)
        self._mark(origin)
        data = await self._call(origin, "/user/musicAcademy/getPlayHistory")
        best: dict[str, dict] = {}
        for row in as_list(data.get("data")):
            if not isinstance(row, dict):
                continue
            sid = pick(row, "songId")
            level = pick(row, "level")
            pct = pick(row, "percentage")
            if sid is None or level is None or pct is None:
                continue
            value = song_rating(level, pct)
            key = str(sid)
            if key not in best or value > best[key]["rating"]:
                try:
                    acc = float(pct)
                except (TypeError, ValueError):
                    acc = 0.0
                best[key] = {
                    "song": _short(pick(row, "songName", default="未知曲目"), 16),
                    "diff": f"{pick(row, 'levelName', default='')} {level}".strip(),
                    "acc": acc,
                    "rating": value,
                }
        items = list(best.values())
        stat = summarize(items, top_n)
        return {
            "peak": stat["peak"],
            "avg": stat["avg"],
            "items": stat["head"],
            "formula": "(定数+2)×ACC",
            "summary": f"池 {len(items)} 首 · 前 {len(stat['head'])} 均值 {stat['avg']:.2f}",
            "footer": "数据源：最近 30 次游玩 · 民间推算，非官方战力",
        }

    async def render_rating_image(self, origin: str) -> Path:
        card = await self.fetch_rating(origin)
        out = self._data_dir / "tmp" / f"rating_{self._safe(origin)}.png"
        return await asyncio.to_thread(_render_rating, card, out)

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
                    # level 是定数（1~20），levelName 是 初级/中级/高级
                    "level": pick(row, "level", "diff", default="-"),
                    "level_name": pick(row, "levelName", default=""),
                    "percentage": pick(row, "percentage", "percent", default="-"),
                    "score": pick(row, "score", default=""),
                    "perfect": pick(row, "perfect", default="-"),
                    "great": pick(row, "great", default="-"),
                    "miss": pick(row, "miss", default="-"),
                    "max_combo": pick(row, "maxCombo", default="-"),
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
