"""维修记录领域服务：确认维修消耗备件后更新备件现有数量，关联故障上报。

B7 供电检修闭环中，维修单是工作流主干：供电检修依据派生出的部件工单、
通用隔离凭证、接替班开工与复电登记都挂在维修单上（领域逻辑见
app.services.repair_flow，专用路由见 app.routers.repair_flow）。
本服务保留原有登记 / 确认 / 撤回动作，并把中文工作流动作转交闭环引擎，
使统一动作接口 POST /api/maintenance/{id}/actions 也能办理整条链路。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.repair_flow import match_workflow_action, repair_flow
from app.store import store


class MaintenanceService(BaseModuleService):
    MODULE = "maintenance"
    ENTITY = "维修记录"
    OPERATION_TERM = "确认维修"
    LIST_FIELDS = ["维修日期", "维修内容", "更换部件", "航标编号", "维修人员",
                   "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["维修日期", "维修内容", "更换部件"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认维修": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def consume_spare(self, part_name: str) -> bool:
        """维修更换部件后扣减备件存量。"""
        spare_rows = store.rows("sparepart")
        for s in spare_rows:
            if s.get("备件名称") == part_name and s.get("status") == "已确认":
                qty = int(s.get("现有数量", 0))
                if qty > 0:
                    s["现有数量"] = str(qty - 1)
                    return True
        return False

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        kind = match_workflow_action(action)
        if kind is not None:
            data = dict(values or {})
            data.setdefault("maintenance_id", entry_id)
            if remark and not data.get("remark") and not data.get("备注"):
                data["备注"] = remark
            dispatch = {
                "basis": repair_flow.register_basis,
                "sign": repair_flow.sign_isolation,
                "reissue": repair_flow.reissue_isolation,
                "start": repair_flow.start_work,
                "takeover": repair_flow.takeover,
                "restore": repair_flow.register_restoration,
                "handover": repair_flow.start_work,
            }.get(kind)
            if dispatch is not None:
                result = dispatch(data)
                if result.get("ok"):
                    entry = (result.get("maintenance") or result.get("order")
                             or result.get("isolation") or {"id": entry_id})
                    return entry, result.get("message", "操作成功")
                return None, result.get("message", "业务规则拒绝该操作")
        return super().run_action(entry_id, action, values, remark)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            part = str(entry.get("更换部件", ""))
            if part:
                consumed = self.consume_spare(part)
                if not consumed:
                    entry["abnormal"] = True
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        return entry, f"{self.ENTITY}已{action}"
