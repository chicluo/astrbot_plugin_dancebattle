# -*- coding: utf-8 -*-
"""舞战纪 HTTP 客户端。

接口约定（从官方 App 逆向得到，实测用）：

    base   = https://message.shenghuayule.com
    query  = 每个请求自动补 productCategory=504
    header = {userId: <用户ID>, token: <登录 token>}

业务错误码藏在 HTTP 200 的 body 里：未登录时返回
``{"code":401,"msg":"Token Expired"}``，必须当鉴权失败处理，
不能当成普通错误重试。
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import urlencode

import aiohttp

from .redact import scrub

PRODUCT_CATEGORY = 504

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 12; Mobile) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36 uni-app"
)


class ApiError(Exception):
    """接口调用失败（网络、结构、业务码）。"""


class AuthError(ApiError):
    """登录态失效，需要重新登录。"""


def _flatten(value) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return str(value)


class WdClient:
    """极薄的 HTTP 封装：不持有业务状态，只负责拼接与错误归一。"""

    def __init__(self, base_url: str, timeout: int = 20) -> None:
        self._base = (base_url or "").rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=max(5, int(timeout or 20)))
        self._session: aiohttp.ClientSession | None = None

    async def _session_or_new(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            try:
                await self._session.close()
            except Exception:  # noqa: BLE001
                pass
        self._session = None

    def _url(self, path: str, query: dict | None) -> str:
        url = path if path.startswith("http") else self._base + "/" + path.lstrip("/")
        q = dict(query or {})
        if "productCategory" not in url:
            q.setdefault("productCategory", PRODUCT_CATEGORY)
        if q:
            url += ("&" if "?" in url else "?") + urlencode(q)
        return url

    async def request(
        self,
        path: str,
        *,
        user_id: int | str = 0,
        token: str = "",
        method: str = "GET",
        query: dict | None = None,
        payload: dict | None = None,
    ) -> dict:
        """发一个请求并返回解析后的 dict。

        成功时返回原始 body；HTTP 4xx/5xx 与业务 401 一律抛异常。
        """
        url = self._url(path, query)
        headers = {
            "userId": str(user_id or 0),
            "token": token or "",
            "content-type": "application/json;charset=UTF-8",
            "User-Agent": DEFAULT_UA,
        }
        session = await self._session_or_new()
        try:
            async with session.request(
                method.upper(), url, headers=headers, json=payload
            ) as resp:
                status = resp.status
                text = await resp.text(errors="replace")
        except asyncio.TimeoutError as exc:  # pragma: no cover - 网络依赖
            raise ApiError("请求超时，稍后再试") from exc
        except aiohttp.ClientError as exc:  # pragma: no cover - 网络依赖
            raise ApiError(f"网络错误：{type(exc).__name__}") from exc

        if not text:
            raise ApiError(f"空响应（HTTP {status}）")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ApiError(scrub(f"返回不是 JSON（HTTP {status}）：{text[:120]}")) from exc
        if not isinstance(data, dict):
            raise ApiError(scrub(f"返回结构异常（HTTP {status}）：{text[:120]}"))

        code = data.get("code")
        msg = _flatten(data.get("msg") or data.get("message") or "")
        if code == 401 or msg == "Token Expired":
            raise AuthError("登录已失效，请重新 /战纪登录")
        if status >= 400:
            raise ApiError(scrub(f"HTTP {status}：{msg or text[:120]}"))
        return data
