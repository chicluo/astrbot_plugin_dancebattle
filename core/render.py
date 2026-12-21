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


def render_rating(card: dict, out_path: Path) -> Path:
    """近期战力卡：最高单曲战力 + 前 N 曲目。

    单曲战力已经是玩家级量级（顶峰 ~2200，对齐舞立方 2100），所以不跨曲求和。
    """
    items = card.get("items") or []
    rows = min(len(items), 10)
    height = 208 + rows * 34 + 44
    img = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, WIDTH, 4], fill=ACCENT)

    _text(draw, (32, 30), "近期战力", _font(22), TEXT_DIM)
    peak = float(card.get("peak", 0) or 0)
    peak_text = f"{peak:.2f}"
    _text(draw, (32, 62), peak_text, _font(56, bold=True), ACCENT)
    _text(draw, (32 + draw.textlength(peak_text, font=_font(56, bold=True)) + 14, 92),
          card.get("formula") or "(定数+2)×ACC", _font(16), TEXT_DIM)
    _text(draw, (32, 126), "最高单曲战力", _font(15), TEXT_DIM)

    right = card.get("summary") or ""
    if right:
        tw = draw.textlength(right, font=_font(16))
        _text(draw, (WIDTH - 32 - tw, 40), right, _font(16), TEXT_DIM)

    y = 158
    header_font = _font(15)
    _text(draw, (32, y), "曲目", header_font, TEXT_DIM)
    _text(draw, (420, y), "难度", header_font, TEXT_DIM)
    _text(draw, (500, y), "ACC", header_font, TEXT_DIM)
    _text(draw, (580, y), "战力", header_font, TEXT_DIM)
    y += 26

    name_font = _font(17)
    for i, item in enumerate(items[:rows]):
        if i % 2 == 0:
            draw.rounded_rectangle([24, y - 4, WIDTH - 24, y + 26], radius=8, fill=BG_SOFT)
        _text(draw, (32, y), "%2d. %s" % (i + 1, item.get("song", "")), name_font, TEXT)
        _text(draw, (420, y), item.get("diff", ""), name_font, TEXT_DIM)
        _text(draw, (500, y), f"{item.get('acc', 0):.2f}%", name_font, TEXT)
        _text(draw, (580, y), f"{item.get('rating', 0):.2f}", name_font, ACCENT)
        y += 34

    foot = card.get("footer") or ""
    if foot:
        _text(draw, (32, height - 34), foot, _font(14), (92, 110, 130))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path
