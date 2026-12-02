"""业务路由汇总：供电检修闭环专用路由在前（含短路径别名），
通用资源路由在后，按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.routers import repair_flow, resource

ROUTERS = [repair_flow, resource]
