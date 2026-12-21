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

from .catalog import Catalog
from .client import ApiError, AuthError, WdClient
from .login import LoginManager
from .rating import RANK_TAGS, TOP_N, build_b15_r15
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
        self.catalog = Catalog(client)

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
    # 登录流程按「发送者」串起来：群里发起、私聊补验证码也能接上。
    # 手机号只在第一次需要用户手输，之后从 phones 表里取。
    async def begin_login(self, sender: str, phone: str, origin: str = "",
                          use_captcha: bool = False):
        """返回 PNG 字节 = 还需要图形码；返回 None = 短信已发出。"""
        return await self._login.begin(sender, phone, origin, use_captcha=use_captcha)

    async def submit_captcha(self, sender: str, code: str) -> None:
        await self._login.verify_captcha(sender, code)

    async def submit_sms(self, sender: str, code: str, origin: str = "") -> dict:
        info = await self._login.verify_sms(sender, code)
        # 群里发起、私聊补验证码时，两边的会话都写一份，省得再登录一次
        targets = [t for t in (info.get("origin"), origin) if t]
        if not targets:
            raise AuthError("找不到要绑定的会话，请重新发 /战纪登录")
        cred = None
        for target in dict.fromkeys(targets):
            cred = await self._store.put(
                target,
                info["user_id"],
                info["token"],
                info.get("name", ""),
                phone=info.get("phone", ""),
            )
        # 记住手机号，下次同一人只发 /战纪登录 就能复用
        await self._store.remember_phone(sender, info.get("phone", ""))
        return cred

    async def remembered_phone(self, sender: str) -> str:
        return await self._store.get_phone(sender)

    async def reusable_phone(self, sender: str) -> tuple[str, str]:
        """返回 (号码, 来源)。来源用于给用户解释清楚复用的是谁的号。"""
        own = await self._store.get_phone(sender)
        if own:
            return own, "self"
        last = await self._store.get_last_phone()
        if last:
            return last, "last"
        return "", ""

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

    async def logout(self, origin: str, sender: str = "", forget_phone: bool = False) -> dict:
        self._login.cancel(sender or origin)
        dropped = await self._store.drop(origin)
        phone_cleared = False
        if forget_phone and sender:
            phone_cleared = await self._store.forget_phone(sender)
        return {"cred": dropped, "phone": phone_cleared}

    async def status(self, origin: str, sender: str = "") -> dict:
        cred = await self._store.get(origin)
        phone, source = await self.reusable_phone(sender) if sender else ("", "")
        return {
            "logged_in": bool(cred),
            "user_id": (cred or {}).get("user_id"),
            "saved_at": (cred or {}).get("saved_at"),
            "pending_stage": self._login.pending_stage(sender or origin),
            "remembered": bool(phone),
            "phone": phone,
            "phone_source": source,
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
        """B15 + R15。

        B15 用 ``myselfBattleRank``（每首歌每个难度的个人最好成绩，全量），
        R15 用 ``getPlayHistory``（最近 30 次游玩）。公式 (定数+2)×ACC，两栏各取平均。
        """
        self._check_cooldown(origin)
        self._mark(origin)

        best_body = await self._call(
            origin, "/user/musicAcademy/myselfBattleRank", query={"tags": RANK_TAGS}
        )
        best_rows: list[dict] = []
        for song in as_list(best_body.get("data")):
            if not isinstance(song, dict):
                continue
            rows = song.get("list")
            if isinstance(rows, list):
                best_rows.extend(r for r in rows if isinstance(r, dict))

        recent_body = await self._call(origin, "/user/musicAcademy/getPlayHistory")
        recent_rows = as_list(recent_body.get("data"))

        card = build_b15_r15(best_rows, recent_rows, top_n)
        card["formula"] = "单曲 =(定数+2)×ACC，两栏各取平均"
        card["summary"] = f"最好成绩 {card['sampled']} 条 · 去重 {card['pool']} 首"
        card["footer"] = "B15 取自全量最好成绩 · R15 取自最近 30 次游玩 · 民间推算"
        return card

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

    async def search_song(self, origin: str, key: str, lang: str = "",
                          limit: int = 8) -> list[dict]:
        """按歌名搜索曲目，顺带带上我自己在这首曲子上的最高成绩。"""
        self._check_cooldown(origin)
        key = (key or "").strip()
        if not key:
            raise ApiError("要给个曲名或关键词：/战纪曲目 <关键词> [国语/粤语/韩语/欧美/其它/日语]")
        cred = await self.cred(origin)
        rows = await self.catalog.search(
            cred["user_id"], cred["token"], key, lang=lang, limit=limit
        )
        self._mark(origin)
        return rows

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
