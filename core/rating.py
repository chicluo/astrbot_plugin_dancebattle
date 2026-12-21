# -*- coding: utf-8 -*-
"""战力推算。

舞战纪**官方没有战力值**，按项目约定的民间公式：

    单曲战力 = (定数 + 2) × ACC

``定数`` 取成绩里的 ``level``（1~20），``ACC`` 用接口给的百分数（如 94.57）。
所以量级是「定数 13、ACC 94.57 → 1418.55」，与舞立方战力顶峰的 2100 对得上。

**不做跨曲汇总**：单曲战力本身已经是玩家级量级，再拿 15 首相加会到几万，
和巅峰 2100 的参照物冲突。这里只给「最高」与「前 15 均值」两个概览值。
"""

from __future__ import annotations

TOP_N = 15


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


def summarize(items: list[dict], top_n: int = TOP_N) -> dict:
    """按战力降序排列，给出最高值与前 N 均值。"""
    ordered = sorted(items, key=lambda x: x.get("rating", 0.0), reverse=True)
    head = ordered[:top_n]
    peak = ordered[0]["rating"] if ordered else 0.0
    avg = round(sum(x["rating"] for x in head) / len(head), 2) if head else 0.0
    return {"peak": peak, "avg": avg, "items": ordered, "head": head}
