"""业务路由汇总：所有模块共用一套资源路由，流水线路由独立注册。"""
from __future__ import annotations

from app.routers import resource, pipeline_routes, loading_routes

# 装车核销有 /api/loading/packings 这类两段固定路径，必须先于通用 /api/{module}/{entry_id} 注册。
ROUTERS = [loading_routes, pipeline_routes, resource]