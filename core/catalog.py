# -*- coding: utf-8 -*-
"""曲目搜索。

数据源：``/song/likeKey``（歌名联想，返回 songList / userList / teamList 三组）。
每首歌带 ``id``（就是 songId）、``songName``、``songSinger``、``languageType``、
``meterPerMinute``、``playCount``、``releaseTime``。

注意 ``languageType`` 与 ``myselfBattleRank`` 里 ``allTags`` 的编号**不是同一套**：
邮递马车 languageType=5（其它）但 allTags 是 6,7,15,16。所以语言过滤走
``languageType``，别拿 tag 编号套。
"""

from __future__ import annotations

import time

from .client import WdClient

# App 的 tabList 顺序：国语 / 粤语 / 韩语 / 欧美 / 其它 / 日语
LANG_NAME = {1: "国语", 2: "粤语", 3: "韩语", 4: "欧美", 5: "其它", 9: "日语"}
LANG_CODE = {
    "国语": 1, "粤语": 2, "韩语": 3, "韩文": 3, "欧美": 4,
    "其它": 5, "其他": 5, "日语": 9,
}

SCORES_TTL = 600  # 「我打过的歌」缓存 10 分钟


class Catalog:
    def __init__(self, client: WdClient) -> None:
        self._client = client
        self._scores: dict[int, tuple[float, dict[str, dict]]] = {}

    async def search(self, user_id, token, key: str, lang: str = "",
                     limit: int = 10) -> list[dict]:
        """按歌名搜索，可选语言过滤。"""
        key = (key or "").strip()
        if not key:
            return []
        body = await self._client.request(
            "/song/likeKey",
            user_id=user_id,
            token=token,
            query={"key": key, "page": 1, "limit": max(limit, 10)},
        )
        node = body.get("data")
        song_list = node.get("songList") if isinstance(node, dict) else None
        rows = (song_list or {}).get("list") if isinstance(song_list, dict) else None
        if not isinstance(rows, list):
            return []

        want = LANG_CODE.get(lang) if lang else None
        mine = await self.my_best(user_id, token)
        out: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            lang_type = row.get("languageType")
            try:
                lang_type = int(lang_type)
            except (TypeError, ValueError):
                lang_type = 0
            if want and lang_type != want:
                continue
            sid = row.get("id") or row.get("songId")
            item = {
                "id": sid,
                "name": row.get("songName") or "未知曲目",
                "singer": row.get("songSinger") or "",
                "lang": LANG_NAME.get(lang_type, "未知"),
                "bpm": row.get("meterPerMinute") or "",
                "play": row.get("playCount") or 0,
                "release": str(row.get("releaseTime") or "")[:7],
                "mine": mine.get(str(sid)) if sid is not None else None,
            }
            out.append(item)
            if len(out) >= limit:
                break
        return out

    async def my_best(self, user_id, token) -> dict[str, dict]:
        """我每首歌的**最高难度**成绩，键是 songId 字符串。"""
        uid = int(user_id)
        cached = self._scores.get(uid)
        if cached and time.time() - cached[0] < SCORES_TTL:
            return cached[1]

        body = await self._client.request(
            "/user/musicAcademy/myselfBattleRank",
            user_id=uid,
            token=token,
            query={"tags": "15"},
        )
        best: dict[str, dict] = {}
        for song in body.get("data") or []:
            if not isinstance(song, dict):
                continue
            sid = song.get("songId")
            rows = song.get("list")
            if sid is None or not isinstance(rows, list):
                continue
            pick = None
            for row in rows:
                if not isinstance(row, dict):
                    continue
                try:
                    level = float(row.get("level") or 0)
                except (TypeError, ValueError):
                    level = 0.0
                if pick is None or level > pick[0]:
                    pick = (level, row)
            if pick:
                row = pick[1]
                best[str(sid)] = {
                    "diff": f"{row.get('levelName') or ''}{row.get('level')}",
                    "acc": row.get("percentage"),
                    "rank": row.get("rankingNum"),
                }
        self._scores[uid] = (time.time(), best)
        return best

    def forget(self, user_id) -> None:
        self._scores.pop(int(user_id), None)
