"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross, resource, verification

# cross 路由必须在 resource 之前注册，否则 /api/cross/* 会被 resource 的动态路由 /{module} 抢先匹配。
# verification 的固定多段路径同样先于 resource 的 /api/{module}/{entry_id} 注册。
ROUTERS = [
    cross.router,
    verification.router,
    verification.alias_router,
    verification.underscore_alias_router,
    resource.router,
]
