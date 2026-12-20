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
