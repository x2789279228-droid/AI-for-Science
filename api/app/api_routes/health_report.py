"""结果健康评分卡聚合（R4 迁至 app/services/health.py）。

本模块保留 re-export——`from app.api_routes.health_report import build_health_report`
等既有导入面不变（routes.py 薄端点与测试）。
"""
from __future__ import annotations

from ..services.health import build_health_report  # noqa: F401 —— re-export

