"""电源状态领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

新增「供电检修办理」入口：在电源状态上以可填的电压/功率阈值，对同一次
采样的成对读数判定检修范围，并形成供电检修依据、派发部件工单
（领域逻辑见 app.services.repair_flow）。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.repair_flow import match_workflow_action, repair_flow
from app.store import store


class PowerService(BaseModuleService):
    MODULE = "power"
    ENTITY = "电源状态"
    OPERATION_TERM = "确认电源"
    ACTION_HOLD = None
    LIST_FIELDS = ["航标编号", "电池电压", "太阳能板功率", "检测日期", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["航标编号", "电池电压", "太阳能板功率"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认电源": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if match_workflow_action(action) == "basis":
            # 以该电源记录里已有的成对读数作为同一次采样默认值，
            # 动作携带的 values（阈值/新读数）优先覆盖。
            row = store.find(self.MODULE, entry_id)
            data: dict[str, Any] = {}
            if row is not None:
                for key in ("航标编号", "电池电压", "太阳能板功率", "检测日期",
                            "登记编号", "负责人", "附注", "采样轮次",
                            "电压阈值", "功率阈值"):
                    if row.get(key) not in (None, ""):
                        data[key] = row.get(key)
            data.update(values or {})
            if remark and not data.get("备注"):
                data["备注"] = remark
            data.setdefault("power_entry_id", entry_id)
            result = repair_flow.register_basis(data)
            if result.get("ok"):
                return result.get("basis") or {"id": entry_id}, result.get("message", "供电检修依据已形成")
            return None, result.get("message", "供电检修判定未通过")
        return super().run_action(entry_id, action, values, remark)
