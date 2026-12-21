# -*- coding: utf-8 -*-
"""个人信息图渲染（Pillow）。纯同步函数，调用方负责丢到线程里跑。"""

from __future__ import annotations

import os
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH = 660
HEIGHT = 360

BG = (16, 24, 35)
BG_SOFT = (26, 38, 54)
ACCENT = (94, 178, 255)
TEXT = (232, 241, 252)
TEXT_DIM = (140, 160, 182)

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def _font(size: int, bold: bool = False):
    candidates = list(FONT_CANDIDATES)
    if bold:
        candidates.insert(0, r"C:\Windows\Fonts\msyhbd.ttc")
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:  # noqa: BLE001
                continue
    return ImageFont.load_default()


def _text(draw: ImageDraw.ImageDraw, xy, text: str, font, fill) -> None:
    draw.text(xy, str(text), font=font, fill=fill)


def render_profile(card: dict, out_path: Path) -> Path:
    """画个人信息卡。``card`` 见 Service.fetch_profile 的返回结构。"""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, WIDTH, 4], fill=ACCENT)

    name = (card.get("name") or "未命名").strip() or "未命名"
    uid = card.get("user_id") or "-"
    _text(draw, (32, 34), name, _font(34, bold=True), TEXT)
    _text(draw, (32, 82), f"ID {uid}", _font(18), TEXT_DIM)

    tag = "舞战纪 · 个人信息"
    tw = draw.textlength(tag, font=_font(18))
    _text(draw, (WIDTH - 32 - tw, 44), tag, _font(18), ACCENT)

    blocks = card.get("blocks") or []
    top = 132
    block_w = (WIDTH - 64) / max(1, len(blocks) or 1)
    for i, item in enumerate(blocks):
        x = 32 + block_w * i
        draw.rounded_rectangle(
            [x, top, x + block_w - 16, top + 108], radius=14, fill=BG_SOFT
        )
        _text(draw, (x + 18, top + 16), item.get("label", ""), _font(16), TEXT_DIM)
        value = str(item.get("value", "-"))
        vf = _font(30, bold=True)
        if draw.textlength(value, font=vf) > block_w - 40:
            vf = _font(20, bold=True)
        _text(draw, (x + 18, top + 46), value, vf, TEXT)

    foot = card.get("footer") or ""
    if foot:
        _text(draw, (32, HEIGHT - 48), foot, _font(16), TEXT_DIM)
    ts = time.strftime("%Y-%m-%d %H:%M")
    tw = draw.textlength(ts, font=_font(14))
    _text(draw, (WIDTH - 32 - tw, HEIGHT - 44), ts, _font(14), (92, 110, 130))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


RATING_WIDTH = 780


def _cut(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_rating(card: dict, out_path: Path) -> Path:
    """B15 + R15 战力卡：顶部总分，下面左右两栏各 15 行。"""
    b15 = card.get("b15") or []
    r15 = card.get("r15") or []
    lines = max(len(b15), len(r15), 1)
    row_h = 30
    head_h = 188
    height = head_h + lines * row_h + 62
    img = Image.new("RGB", (RATING_WIDTH, height), BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, RATING_WIDTH, 4], fill=ACCENT)

    _text(draw, (28, 24), "近期战力", _font(20), TEXT_DIM)

    total_text = f"{float(card.get('total', 0) or 0):.2f}"
    big = _font(52, bold=True)
    _text(draw, (28, 52), total_text, big, ACCENT)
    tw = draw.textlength(total_text, font=big)
    _text(draw, (28 + tw + 16, 56), "B15 + R15", _font(18), TEXT_DIM)
    _text(draw, (28, 116),
          f"B15 {float(card.get('b15_avg', 0) or 0):.2f}"
          f"   ·   R15 {float(card.get('r15_avg', 0) or 0):.2f}",
          _font(17), TEXT)
    _text(draw, (28, 138),
          card.get("formula") or "单曲 =(定数+2)×ACC，取平均",
          _font(14), (92, 110, 130))

    summary = card.get("summary") or ""
    if summary:
        sw = draw.textlength(summary, font=_font(14))
        _text(draw, (RATING_WIDTH - 28 - sw, 30), summary, _font(14), TEXT_DIM)

    col_w = (RATING_WIDTH - 56) // 2
    for ci, (title, items, color) in enumerate((
        ("B15 · 最佳", b15, ACCENT),
        ("R15 · 最近", r15, (150, 220, 160)),
    )):
        x = 28 + ci * (col_w + 12)
        _text(draw, (x, head_h - 24), title, _font(15), color)
        y = head_h
        for i, item in enumerate(items[:15]):
            if i % 2 == 0:
                draw.rounded_rectangle(
                    [x - 6, y - 3, x + col_w - 4, y + row_h - 6], radius=7, fill=BG_SOFT
                )
            _text(draw, (x + 2, y), f"{i + 1:>2}", _font(13), (92, 110, 130))
            _text(draw, (x + 30, y), _cut(item.get("song", ""), 13), _font(14), TEXT)
            _text(draw, (x + 30 + 168, y), item.get("diff", ""), _font(12), TEXT_DIM)
            _text(draw, (x + col_w - 78, y), f"{item.get('rating', 0):.0f}", _font(14), color)
            y += row_h

    foot = card.get("footer") or ""
    if foot:
        _text(draw, (28, height - 30), foot, _font(13), (92, 110, 130))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path
