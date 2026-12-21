# -*- coding: utf-8 -*-
"""手机号登录状态机。

官方 App 的登录链路（从 ``telB / telC / login`` 三个页面还原）：

    1. GET  /user/getCaptcha?phone=…        返回 base64 图形码（4 位）
    2. GET  /user/checkCaptcha?phone=&uuid=  校验图形码，错了走 HTTP 4xx
    3. GET  /user/resendCode?phone=          下发短信验证码（4 位）
    4. POST /user/mobileLogin?phone=&code=   换 token

没有可给插件扫的二维码（App 里那个扫码是 App 去扫别人），所以只能走这条。
状态只保存在内存里，5 分钟过期。
"""

from __future__ import annotations

import base64
import binascii
import time

from .client import ApiError, WdClient

STAGE_CAPTCHA = "captcha"
STAGE_SMS = "sms"

TTL_SECONDS = 300


class LoginManager:
    def __init__(self, client: WdClient, app_version: str = "") -> None:
        self._client = client
        self._app_version = (app_version or "").strip()
        # 用「发送者」而不是「会话」做 key：群里发起登录、私聊补验证码也能接上。
        # sender_id -> {"phone", "stage", "ts", "origin"}
        self._pending: dict[str, dict] = {}

    # ---------------------------------------------------------- 内部
    def _gc(self) -> None:
        now = time.time()
        dead = [k for k, v in self._pending.items() if now - v["ts"] > TTL_SECONDS]
        for k in dead:
            self._pending.pop(k, None)

    def _touch(self, origin: str) -> dict | None:
        self._gc()
        item = self._pending.get(origin)
        if not item:
            return None
        item["ts"] = time.time()
        return item

    # ---------------------------------------------------------- 对外
    def pending_stage(self, origin: str) -> str:
        item = self._touch(origin)
        return item["stage"] if item else ""

    def cancel(self, origin: str) -> None:
        self._pending.pop(origin, None)

    async def begin(self, sender: str, phone: str, origin: str = "",
                    use_captcha: bool = False) -> bytes | None:
        """第一步。

        默认**跳过图形码**直接发短信：实测 ``/user/resendCode`` 不校验图形码前置，
        返回 ``{"code":0}`` 就算发出去。这一步能省掉一次来回，体验接近小程序。

        ``use_captcha=True`` 才会走官方 App 的三段式（拉图形码 → 校验 → 发短信），
        留给「直接发短信被风控拦下」时兜底。

        返回 PNG 字节表示「接下来要你回图形码」，返回 ``None`` 表示短信已发出。

        ``origin`` 是发起登录的会话，登录成功后 token 会写到这个会话上——
        群里发起、私聊收验证码时，token 仍归群里那份。
        """
        phone = (phone or "").strip()
        if not phone.isdigit() or not (5 <= len(phone) <= 20):
            raise ApiError("手机号看着不对，发 /战纪登录 <手机号> 再来一次")

        if not use_captcha:
            try:
                data = await self._client.request(
                    "/user/resendCode", query={"phone": phone}
                )
                if data.get("code") in (0, 1) or "data" in data:
                    self._pending[sender] = {
                        "phone": phone,
                        "stage": STAGE_SMS,
                        "ts": time.time(),
                        "origin": origin,
                    }
                    return None
                raise ApiError(str(data.get("msg") or "短信发送失败"))
            except ApiError:
                # 直接发被拦（触发风控或接口改了）→ 回退图形码流程
                pass

        data = await self._client.request("/user/getCaptcha", query={"phone": phone})
        raw = data.get("data")
        if not isinstance(raw, str) or not raw:
            raise ApiError("没拿到图形验证码，稍后再试")
        if raw.startswith("data:"):
            raw = raw.split(",", 1)[-1]
        try:
            blob = base64.b64decode(raw, validate=False)
        except (binascii.Error, ValueError) as exc:
            raise ApiError("图形验证码解码失败") from exc
        if len(blob) < 128:
            raise ApiError("图形验证码内容异常")
        self._pending[sender] = {
            "phone": phone,
            "stage": STAGE_CAPTCHA,
            "ts": time.time(),
            "origin": origin,
        }
        return blob

    async def verify_captcha(self, sender: str, code: str) -> None:
        """第二步：校验图形码，通过后触发短信。"""
        code = (code or "").strip()
        item = self._touch(sender)
        if not item or item["stage"] != STAGE_CAPTCHA:
            raise ApiError("没有待验证的登录，先发 /战纪登录 <手机号>")
        if not code:
            raise ApiError("请把图形码一起发过来：/战纪验证码 1234")
        await self._client.request(
            "/user/checkCaptcha", query={"phone": item["phone"], "uuid": code}
        )
        await self._client.request("/user/resendCode", query={"phone": item["phone"]})
        item["stage"] = STAGE_SMS
        item["ts"] = time.time()

    async def verify_sms(self, sender: str, code: str) -> dict:
        """第三步：短信码换 token，返回凭据 dict。"""
        code = (code or "").strip()
        item = self._touch(sender)
        if not item or item["stage"] != STAGE_SMS:
            raise ApiError("还没有走到短信验证这一步，先发 /战纪登录 <手机号>")
        if not code:
            raise ApiError("请把短信验证码一起发过来：/战纪短信码 1234")
        query = {"phone": item["phone"], "code": code}
        if self._app_version:
            query["appVersion"] = self._app_version
        data = await self._client.request(
            "/user/mobileLogin", method="POST", query=query
        )
        node = data.get("data")
        if not isinstance(node, dict):
            raise ApiError(f"登录失败：{data.get('msg') or '返回结构异常'}")
        token = node.get("token") or ""
        user_id = node.get("UserID") or node.get("id") or node.get("userId") or 0
        if not token:
            ban = node.get("banTime")
            if ban:
                raise ApiError(f"账号被封禁至 {ban}，无法登录")
            raise ApiError(f"登录失败：{data.get('msg') or '没拿到 token'}")
        self._pending.pop(sender, None)
        return {
            "user_id": user_id,
            "token": token,
            "name": node.get("displayName") or node.get("DisplayName") or node.get("name") or "",
            "phone": item["phone"],
            "origin": item.get("origin") or "",
        }
