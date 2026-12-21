# -*- coding: utf-8 -*-
"""战力推算。

舞战纪**官方没有战力值**，按项目约定的民间公式：

    单曲战力 = (定数 + 2) × ACC

``定数`` 取成绩里的 ``level``（1~20），``ACC`` 用接口给的百分数（如 94.57）。
量级参照：定数 13、ACC 94.57% → 1418.55。

汇总沿用音游常见的 **B15 + R15**：

* **B15（Best）**：``/user/musicAcademy/myselfBattleRank`` 返回的是「每首歌每个难度的
  个人最好成绩」，全量、不带分页（用 ``tags`` 全集过滤即可）。按曲去重取最高后取前 15 平均。
* **R15（Recent）**：``/user/musicAcademy/getPlayHistory`` 的最近 15 次游玩（固定 30 条上限），
  同一首重复出现也保留。
"""

from __future__ import annotations

TOP_N = 15

# myselfBattleRank 的 tags 是标签过滤（OR 关系）。实测：
#   1 国语 / 2 粤语 / 3 韩语 / 4 欧美 / 5 其它 / 9 日语   ← 和 App 的 langType 一致
#   15 = 全集（每首歌的 allTags 里都带 15，单查它返回全部 156 首）
# 所以取全集只要 tags=15，不用把语言编号全列一遍。
RANK_TAGS = "15"


def song_rating(level, percentage) -> float:
    """(定数 + 2) × ACC，ACC 以百分数计。传 0~1 也能吃。"""
    try:
        lv = float(level)
        acc = float(percentage)
    except (TypeError, ValueError):
        return 0.0
    if acc <= 1.0:  # 调用方给的是 0~1 的小数
        acc *= 100.0
    if lv <= 0 or acc <= 0:
        return 0.0
    if acc > 100.0:  # 异常值别把量级带飞
        acc = 100.0
    return round((lv + 2.0) * acc, 4)


def _avg(items: list[dict]) -> float:
    if not items:
        return 0.0
    return round(sum(x.get("rating", 0.0) for x in items) / len(items), 2)


def _to_item(row: dict) -> dict | None:
    if not isinstance(row, dict):
        return None
    level = row.get("level")
    pct = row.get("percentage")
    if level is None or pct is None:
        return None
    try:
        acc = float(pct)
    except (TypeError, ValueError):
        return None
    return {
        "sid": str(row.get("songId") or ""),
        "song": row.get("songName") or "未知曲目",
        "diff": f"{row.get('levelName') or ''} {level}".strip(),
        "acc": acc,
        "rating": song_rating(level, pct),
        "time": str(row.get("addTime") or "")[:16],
        "rank": row.get("rankingNum") or "",
    }


def build_b15_r15(best_rows: list[dict], recent_rows: list[dict],
                  top_n: int = TOP_N) -> dict:
    """``best_rows`` 来自 myselfBattleRank（全量最好），``recent_rows`` 来自 getPlayHistory。"""
    best_items = [x for x in (_to_item(r) for r in best_rows) if x]
    recent_items = [x for x in (_to_item(r) for r in recent_rows) if x]

    # B15：同一首曲的多个难度只留战力最高的那条，再取前 N
    dedup: dict[str, dict] = {}
    for item in best_items:
        key = item["sid"] or item["song"]
        if key not in dedup or item["rating"] > dedup[key]["rating"]:
            dedup[key] = item
    b15 = sorted(dedup.values(), key=lambda x: x["rating"], reverse=True)[:top_n]

    # R15：接口按时间倒序，直接取前 N（保留重复曲目）
    r15 = recent_items[:top_n]

    b15_avg = _avg(b15)
    r15_avg = _avg(r15)
    return {
        "b15": b15,
        "r15": r15,
        "b15_avg": b15_avg,
        "r15_avg": r15_avg,
        "total": round(b15_avg + r15_avg, 2),
        "pool": len(dedup),
        "sampled": len(best_items),
    }
