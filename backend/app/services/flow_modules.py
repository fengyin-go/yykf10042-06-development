"""供电检修闭环产物的通用模块服务：让依据 / 工单 / 隔离单 / 交接记录
也能走统一资源接口（列表、检索、详情、登记）。业务闭环动作在
app.services.repair_flow 与 app.routers.repair_flow 中实现。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.repair_flow import match_workflow_action, repair_flow


class FlowArtifactService(BaseModuleService):
    """闭环产物共享骨架：把针对本集合的中文开工/重办动作转交领域引擎。"""

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None,
                   remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        kind = match_workflow_action(action)
        data = dict(values or {})
        if remark and "remark" not in data and "备注" not in data:
            data["备注"] = remark
        result: dict[str, Any] | None = None
        if kind == "start" and self.MODULE == "repair_order":
            data.setdefault("order_id", entry_id)
            result = repair_flow.start_work(data)
        elif kind == "reissue" and self.MODULE == "isolation":
            data.setdefault("isolation_id", entry_id)
            result = repair_flow.reissue_isolation(data)
        elif kind == "sign" and self.MODULE == "isolation":
            cert = self.get_entry(entry_id)
            if cert is not None:
                data.setdefault("maintenance_id", cert.get("维修单id"))
                data.setdefault("isolation_id", entry_id)
            result = repair_flow.reissue_isolation(data)
        elif kind == "restore":
            result = repair_flow.register_restoration(data)
        elif kind == "basis":
            result = repair_flow.register_basis(data)
        if result is not None:
            if result.get("ok"):
                entry = result.get("order") or result.get("isolation") or result.get("basis") \
                    or result.get("maintenance") or {"id": entry_id}
                return entry, result.get("message", "操作成功")
            return None, result.get("message", "业务规则拒绝该操作")
        return super().run_action(entry_id, action)


class RepairBasisService(FlowArtifactService):
    MODULE = "repair_basis"
    ENTITY = "供电检修依据"
    LIST_FIELDS = ["basis_no", "航标编号", "采样轮次", "电池电压", "太阳能板功率",
                   "电压阈值", "功率阈值", "检修范围", "办理人", "附注"]
    REQUIRED_FIELDS = ["航标编号"]
    STATUS_ORDER = ["已形成", "已采用", "已撤回"]
    ACTION_RULES = {"采用依据": "已采用", "撤回依据": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回依据"]


class RepairOrderService(FlowArtifactService):
    MODULE = "repair_order"
    ENTITY = "部件检修工单"
    LIST_FIELDS = ["order_no", "航标编号", "部件", "工单类型", "标题", "班组",
                   "依据编号", "隔离凭证号", "交接记录id", "创建来源"]
    REQUIRED_FIELDS = ["航标编号", "部件"]
    STATUS_ORDER = ["未开工", "已开工", "已完成", "已撤回"]
    ACTION_RULES = {"完成检修": "已完成", "撤回工单": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回工单"]


class IsolationService(FlowArtifactService):
    MODULE = "isolation"
    ENTITY = "隔离凭证"
    LIST_FIELDS = ["cert_no", "航标编号", "隔离类型", "签署人", "签署时间",
                   "接用班组", "重办次数", "签署备注"]
    REQUIRED_FIELDS = ["航标编号", "隔离类型"]
    STATUS_ORDER = ["待签署", "有效", "已接用", "已重办", "已失效"]
    ACTION_RULES = {"作废隔离": "已失效", "撤回隔离": "已失效"}
    NEGATIVE_ACTIONS = ["作废隔离", "撤回隔离"]


class HandoverService(FlowArtifactService):
    MODULE = "handover"
    ENTITY = "交接记录"
    LIST_FIELDS = ["handover_no", "航标编号", "工单编号", "部件", "接用班组",
                   "隔离凭证号", "实际依据编号", "办理路径", "交接时间"]
    REQUIRED_FIELDS = ["航标编号", "接用班组"]
    STATUS_ORDER = ["已交接", "已撤回"]
    ACTION_RULES = {"撤回交接": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回交接"]
