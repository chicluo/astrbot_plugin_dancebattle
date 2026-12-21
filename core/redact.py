# -*- coding: utf-8 -*-
"""日志与回显脱敏。

用户发出的消息原文会被 AstrBot 核心原样写进 ``data/logs/astrbot.log``，
这一层插件管不了。但凡**插件自己**写出去的——报错回显、``logger``、
异常信息——都不该带完整手机号。

规则：11 位大陆手机号**整段替换成 ``[号码已隐藏]``**，连前后缀都不留；
其它内容原样返回。打码（``138****5678``）也等于泄露了 7 位，所以不做打码。
"""

from __future__ import annotations

import re

_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")


def scrub(text) -> str:
    """把文本里的手机号打码。非字符串先转 str，None 返回空串。"""
    if text is None:
        return ""
    return _PHONE_RE.sub("[号码已隐藏]", str(text))
