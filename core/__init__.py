# -*- coding: utf-8 -*-
"""舞战纪业务核心：不依赖 AstrBot，可单独移植到其它框架。"""

from .client import ApiError, AuthError, WdClient
from .login import LoginManager
from .service import Service
from .store import Store

__all__ = [
    "ApiError",
    "AuthError",
    "LoginManager",
    "Service",
    "Store",
    "WdClient",
]
