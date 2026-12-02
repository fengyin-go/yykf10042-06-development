"""供电检修闭环领域服务。

把「电源状态」里成对的电压 / 功率读数变成可执行的供电检修依据，
并串起维修单、部件检查工单、通用隔离凭证、接替班开工与复电登记：

规则（业务规程，全部在本模块落实，路由层不做判断）：
1. 电压与功率必须取自同一次采样——一次办理同时提交一对读数，缺一不可。
2. 只低一项时只派对应部件（电压低→电池检查；功率低→面板检查）；
   两项都低才派电池+面板联合检修；都不低不派工。
3. 每笔工单固化生成它的那次采样与检查范围；已经开工的工单保留原依据，
   后续新依据只在维修单上更新关联的「未开工」工单的依据索引与事件。
4. 隔离凭证只对同一航标的「本次未复电」状态有效；它是开工核验凭据，
   不能代替某个部件的开工确认——签署隔离不会把任何工单置为已开工。
5. 同一航标未复电时，接替班可以接用现有隔离直接开工，也可以由现场员
   重新签办（重办）后开工；同一个开工入口两种路径都支持，交接记录写明
   实际采用的供电检修依据。
6. 航标登记复电后，复电前的隔离一律不能放行；其他航标（如 B8）的隔离
   因航标不一致也不能放行 B7 的开工。

所有跨集合写入都在 Store.edit_many 的单个 SQLite 事务内完成。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.store import store

# ---- 集合（与 seed.py 中的模块 key 对应） ---------------------------------
MAINT = "maintenance"          # 维修记录（B7/B8 维修单）
POWER = "power"                # 电源状态（同次采样读数留痕）
BASIS = "repair_basis"         # 供电检修依据
ORDERS = "repair_order"        # 部件检查 / 联合检修工单
ISOLATION = "isolation"        # 隔离凭证（隔离单）
HANDOVER = "handover"          # 交接记录

FLOW_MODULES = [MAINT, POWER, BASIS, ORDERS, ISOLATION, HANDOVER]

DEFAULT_VOLTAGE_THRESHOLD = 11.0
DEFAULT_POWER_THRESHOLD = 15.0

STATUS_ORDER_PENDING = "未开工"
STATUS_STARTED = "已开工"
STATUS_DONE = "已完成"

CERT_VALID = "有效"
CERT_IN_USE = "已接用"
CERT_SUPERSEDED = "已重办"
CERT_INVALID = "已失效"

# 开工核验失败码（供路由 / 脚本 / 前端精确识别）
CODE_MISSING_CERT = "ISOLATION_MISSING"
CODE_BEACON_MISMATCH = "ISOLATION_BEACON_MISMATCH"
CODE_POWER_RESTORED = "POWER_RESTORED"
CODE_SUPERSEDED = "ISOLATION_SUPERSEDED"
CODE_CERT_INVALID = "ISOLATION_INVALID"
CODE_ORDER_STARTED = "ORDER_ALREADY_STARTED"
CODE_ORDER_AMBIGUOUS = "ORDER_AMBIGUOUS"
CODE_ORDER_NOT_FOUND = "ORDER_NOT_FOUND"


class FlowError(ValueError):
    """可预期的业务办理错误，消息可直接展示给办理人。"""


# ---- 通用小工具 -----------------------------------------------------------

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


_NORM_DROP_CHARS = " \t\r\n　_-（）()[]【】:：.／/、，,。"


def _norm_key(key: Any) -> str:
    text = str(key).strip().lower()
    for ch in _NORM_DROP_CHARS:
        text = text.replace(ch, "")
    return text


def pick(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """按候选字段名取值，支持中英文 key、空格与大小写差异。"""
    if not isinstance(data, dict):
        return default
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    normalized = {_norm_key(k): v for k, v in data.items()}
    for key in keys:
        nk = _norm_key(key)
        if nk in normalized and normalized[nk] not in (None, ""):
            return normalized[nk]
    return default


def merge_sample(data: dict[str, Any]) -> dict[str, Any]:
    """允许把成对读数放在 sample/采样/reading 子对象里，展平到顶层。"""
    sample = pick(data, "sample", "采样", "采样数据", "reading", "读数", "measurement")
    if isinstance(sample, dict):
        merged = {**sample, **data}
        return merged
    return data


def as_number(value: Any, label: str) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise FlowError(f"缺少{label}：电压与功率必须取自同一次采样，请同时填写{label}")
    if isinstance(value, bool):
        raise FlowError(f"{label}不是有效数值：{value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    if not match:
        raise FlowError(f"{label}不是有效数值：{value!r}")
    return float(match.group())


def integral_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def by_id(rows: list[dict[str, Any]], value: Any) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    try:
        target = int(value)
    except (TypeError, ValueError):
        return None
    return next((row for row in rows if int(row.get("id", -1) or -1) == target), None)


def by_no(rows: list[dict[str, Any]], value: Any, *keys: str) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    target = str(value).strip()
    for row in rows:
        for key in keys:
            if str(row.get(key, "")).strip() == target:
                return row
    return None


def beacon_of(data: dict[str, Any]) -> str:
    beacon = pick(data, "航标编号", "航标", "航标号", "beacon", "beacon_no", "beaconCode", "beacon_id")
    return str(beacon).strip() if beacon is not None else ""


def same_beacon(a: Any, b: Any) -> bool:
    return str(a or "").strip().upper() == str(b or "").strip().upper() and bool(str(a or "").strip())


def add_event(row: dict[str, Any], event: str, detail: str = "", *, at: str | None = None) -> None:
    events = row.setdefault("事件", [])
    events.append({"时间": at or now_text(), "事件": event, "明细": detail})


def fail(message: str, code: str | None = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "message": message}
    if code:
        result["code"] = code
    result.update(extra)
    return result


# ---- 纯规则：成对采样 → 检修范围 ------------------------------------------

def judge_scope(
    voltage: float,
    power: float,
    voltage_threshold: float = DEFAULT_VOLTAGE_THRESHOLD,
    power_threshold: float = DEFAULT_POWER_THRESHOLD,
) -> dict[str, Any]:
    """按同一次采样的一对读数判定派工范围。

    低于阈值（严格小于）才算偏低；两项都低才联合检修。
    """
    voltage_low = voltage < voltage_threshold
    power_low = power < power_threshold
    if voltage_low and power_low:
        return {
            "voltage_low": True,
            "power_low": True,
            "scope_code": "joint",
            "components": ["电池", "面板"],
            "component": "电池、面板",
            "order_type": "联合检修",
            "scope_label": "电池与面板联合检修",
            "dispatch": "联合检修",
        }
    if voltage_low:
        return {
            "voltage_low": True,
            "power_low": False,
            "scope_code": "battery",
            "components": ["电池"],
            "component": "电池",
            "order_type": "电池检查",
            "scope_label": "电池检查",
            "dispatch": "电池检查",
        }
    if power_low:
        return {
            "voltage_low": False,
            "power_low": True,
            "scope_code": "panel",
            "components": ["面板"],
            "component": "面板",
            "order_type": "面板检查",
            "scope_label": "面板检查",
            "dispatch": "面板检查",
        }
    return {
        "voltage_low": False,
        "power_low": False,
        "scope_code": "normal",
        "components": [],
        "component": "",
        "order_type": "",
        "scope_label": "电压与功率均达阈值，无需派工",
        "dispatch": "无需检修",
    }


def basis_summary(*, round_label: str, voltage: float, power: float,
                  voltage_threshold: float, power_threshold: float,
                  decision: dict[str, Any]) -> str:
    parts = [
        f"{round_label or '本次'}同次采样：电压{integral_number(voltage)}V"
        f"（阈值{integral_number(voltage_threshold)}V，{'偏低' if decision['voltage_low'] else '正常'}）",
        f"功率{integral_number(power)}W（阈值{integral_number(power_threshold)}W，"
        f"{'偏低' if decision['power_low'] else '正常'}）",
        f"判定：{decision['scope_label']}",
    ]
    return "；".join(parts)


# ---- 工作流动作名归一（兼容中文动作入口） ----------------------------------

_ACTION_ALIASES: list[tuple[str, str]] = [
    ("供电检修办理", "basis"), ("办理供电检修", "basis"), ("供电检修判定", "basis"),
    ("形成供电检修依据", "basis"), ("供电检修依据", "basis"), ("检修范围判定", "basis"),
    ("成对采样判定", "basis"), ("电源检修判定", "basis"), ("供电检修", "basis"),
    ("判定检修范围", "basis"), ("检修判定", "basis"), ("阈值判定", "basis"),
    ("签署通用隔离", "sign"), ("签妥通用隔离", "sign"), ("通用隔离签署", "sign"),
    ("签署隔离", "sign"), ("签隔离", "sign"), ("签发隔离", "sign"), ("签妥隔离", "sign"),
    ("隔离签署", "sign"), ("办理隔离", "sign"), ("隔离签发", "sign"),
    ("重新签办隔离", "reissue"), ("重办隔离", "reissue"), ("重新签署隔离", "reissue"),
    ("重签隔离", "reissue"), ("隔离重办", "reissue"), ("换签隔离", "reissue"),
    ("重新办理隔离", "reissue"), ("重新签办", "reissue"),
    ("受理面板开工", "start"), ("办理开工", "start"), ("受理开工", "start"),
    ("部件开工", "start"), ("开工确认", "start"), ("确认开工", "start"),
    ("开工受理", "start"), ("开工", "start"),
    ("接班接手", "takeover"), ("接替接手", "takeover"), ("接手开工", "takeover"),
    ("接班开工", "takeover"), ("接手办理", "takeover"), ("同一个开工入口", "takeover"),
    ("接手", "takeover"),
    ("登记复电", "restore"), ("复电登记", "restore"), ("确认复电", "restore"),
    ("恢复供电登记", "restore"), ("登记恢复供电", "restore"), ("复电", "restore"),
    ("办理交接", "handover"), ("接班交接", "handover"), ("交接记录", "handover"),
    ("登记交接", "handover"), ("交接", "handover"),
]


def match_workflow_action(action: str | None) -> str | None:
    """把界面/通用动作接口里的中文动作名归一到工作流种类。"""
    if not action:
        return None
    norm = re.sub(r"[\s　\(\)（）\[\]【】:：/、，,。.！!？?]+", "", str(action))
    best: tuple[int, str] | None = None
    for alias, kind in _ACTION_ALIASES:
        if alias in norm:
            score = len(alias)
            if best is None or score > best[0]:
                best = (score, kind)
    return best[1] if best else None


# ---- 领域服务 -------------------------------------------------------------

class RepairFlowService:
    """供电检修闭环的全部用例；每个公开方法返回可直接序列化的结果字典。"""

    # ===== 办理入口：阈值 + 同次采样 → 依据 + 派工 ==========================

    def register_basis(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = merge_sample(raw or {})
        try:
            beacon = beacon_of(data)
            if not beacon:
                return fail("缺少航标编号：供电检修依据必须绑定具体航标（如 B7）", "BEACON_MISSING")
            voltage = as_number(pick(data, "电池电压", "电压", "采样电压", "voltage", "v"), "电池电压")
            power = as_number(pick(data, "太阳能板功率", "功率", "采样功率", "power", "w"), "太阳能板功率")
            v_th = as_number(
                pick(data, "电压阈值", "阈值电压", "电压门槛", "voltage_threshold", "v_threshold",
                     default=DEFAULT_VOLTAGE_THRESHOLD),
                "电压阈值",
            )
            p_th = as_number(
                pick(data, "功率阈值", "阈值功率", "功率门槛", "power_threshold", "p_threshold",
                     default=DEFAULT_POWER_THRESHOLD),
                "功率阈值",
            )
        except FlowError as exc:
            return fail(str(exc), "INVALID_READING")

        round_label = str(pick(data, "采样轮次", "轮次", "测量轮次", "round", "sample_round",
                               default="") or "").strip()
        operator = str(pick(data, "办理人", "操作员", "登记人", "operator", "handler",
                            "负责人", default="") or "").strip()
        remark = str(pick(data, "备注", "说明", "remark", "note", default="") or "").strip()
        sample_time = str(pick(data, "检测时间", "采样时间", "测量时间", "sampled_at",
                               "sample_time", default=now_text()) or now_text())

        decision = judge_scope(voltage, power, v_th, p_th)
        summary = basis_summary(
            round_label=round_label, voltage=voltage, power=power,
            voltage_threshold=v_th, power_threshold=p_th, decision=decision,
        )

        with store.edit_many(FLOW_MODULES) as snap:
            maint_rows = snap[MAINT]
            power_rows = snap[POWER]
            basis_rows = snap[BASIS]
            order_rows = snap[ORDERS]

            maintenance = self._resolve_maintenance(snap, data)
            created_maint = False
            if maintenance is None:
                maintenance = self._build_maintenance(
                    maint_rows, beacon=beacon, round_label=round_label,
                    decision=decision, operator=operator, remark=remark, sample_time=sample_time,
                )
                maint_rows.append(maintenance)
                created_maint = True
            else:
                if not maintenance.get("航标编号"):
                    maintenance["航标编号"] = beacon
                maintenance.setdefault("流程事件", [])

            # 同一次采样在电源状态留痕（一对读数写在同一条记录里）。
            power_row = self._build_power_sample(
                power_rows, beacon=beacon, voltage=voltage, power=power,
                v_th=v_th, p_th=p_th, round_label=round_label, sample_time=sample_time,
                operator=operator, basis_id=None, remark=remark,
            )
            power_rows.append(power_row)

            basis_id = next_id(basis_rows)
            basis_no = self._code(basis_rows, "basis_no", "BAS", beacon)
            basis = {
                "id": basis_id,
                "basis_no": basis_no,
                "登记编号": basis_no,
                "status": "已形成",
                "pending": False,
                "abnormal": bool(decision["voltage_low"] or decision["power_low"]),
                "航标编号": beacon,
                "采样轮次": round_label,
                "检测时间": sample_time,
                "电池电压": integral_number(voltage),
                "太阳能板功率": integral_number(power),
                "电压阈值": integral_number(v_th),
                "功率阈值": integral_number(p_th),
                "电压偏低": decision["voltage_low"],
                "功率偏低": decision["power_low"],
                "同次采样": True,
                "检修范围": decision["scope_label"],
                "范围代码": decision["scope_code"],
                "范围部件": decision["components"],
                "判定": decision,
                "判定说明": summary,
                "电源记录id": power_row["id"],
                "维修单id": maintenance["id"],
                "维修单编号": maintenance.get("登记编号", ""),
                "工单ids": [],
                "工单编号": [],
                "办理人": operator,
                "附注": remark,
                "创建时间": now_text(),
                "事件": [{"时间": now_text(), "事件": "供电检修依据形成", "明细": summary}],
            }
            power_row["供电依据id"] = basis_id
            basis_rows.append(basis)
            maintenance.setdefault("供电依据ids", []).append(basis_id)
            add_event(maintenance, "供电检修依据形成", f"{basis_no}：{summary}")

            # 按判定派工：单项低只派对应部件；两项低派联合检修；正常不派。
            created_orders: list[dict[str, Any]] = []
            if decision["scope_code"] != "normal":
                order = self._build_order(
                    order_rows, maintenance=maintenance, basis=basis, decision=decision,
                    round_label=round_label, source="供电检修办理", status=STATUS_ORDER_PENDING,
                )
                order_rows.append(order)
                created_orders.append(order)
                basis["工单ids"].append(order["id"])
                basis["工单编号"].append(order["order_no"])
                maintenance.setdefault("工单ids", []).append(order["id"])
                add_event(
                    maintenance,
                    "派工",
                    f"依据 {basis_no} 派发{decision['order_type']}工单 {order['order_no']}"
                    f"（{order['status']}）",
                )

            # 维修记录据新依据更新关联的「未开工」单：登记最新依据索引与事件；
            # 已开工工单的采用采样与原检查范围原样保留，绝不改写。
            updated_pending: list[dict[str, Any]] = []
            for order in order_rows:
                if order["id"] in {o["id"] for o in created_orders}:
                    continue
                if order.get("维修单id") != maintenance["id"]:
                    continue
                if order.get("status") == STATUS_ORDER_PENDING:
                    order["最新依据id"] = basis_id
                    order["最新依据编号"] = basis_no
                    add_event(
                        order, "关联依据更新",
                        f"维修单按最新供电检修依据 {basis_no} 核对：{summary}"
                        f"；本工单仍采用生成时的采样与检查范围（{order.get('检查范围','')}）",
                    )
                    updated_pending.append(order)
                else:
                    add_event(
                        order, "依据变更核验",
                        f"新依据 {basis_no} 形成；工单已开工，保留原采用采样与检查范围，不随新依据改变",
                    )

            message = self._basis_message(basis_no, decision, created_orders, created_maint)
            return {
                "ok": True,
                "message": message,
                "basis": basis,
                "decision": decision,
                "summary": summary,
                "maintenance": maintenance,
                "power_record": power_row,
                "orders": created_orders,
                "updated_pending_orders": updated_pending,
            }

    # ===== 检查工单登记（用于补录既有/已开工检查及其原依据） ===============

    def register_order(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = merge_sample(raw or {})
        with store.edit_many(FLOW_MODULES) as snap:
            maintenance = self._resolve_maintenance(snap, data)
            if maintenance is not None:
                beacon = self._infer_beacon(snap, maintenance, data)
            else:
                beacon = beacon_of(data)
            if not beacon:
                return fail("登记检查工单缺少航标编号或有效维修单", "BEACON_MISSING")
            if maintenance is None:
                decision = judge_scope(
                    float(pick(data, "电压", "电池电压", default=DEFAULT_VOLTAGE_THRESHOLD - 1) or 10),
                    float(pick(data, "功率", "太阳能板功率", default=DEFAULT_POWER_THRESHOLD - 5) or 10),
                )
                maintenance = self._build_maintenance(
                    snap[MAINT], beacon=beacon, round_label="补录", decision=decision,
                    operator=str(pick(data, "办理人", "负责人", default="") or ""),
                    remark=str(pick(data, "备注", default="") or ""), sample_time=now_text(),
                )
                snap[MAINT].append(maintenance)

            component = str(pick(data, "部件", "检查部件", "component", default="电池") or "电池").strip()
            order_type = str(pick(data, "工单类型", "检查范围", "scope", default="") or "").strip()
            if not order_type:
                order_type = self._order_type_for_component(component)
            status = str(pick(data, "状态", "status", default=STATUS_ORDER_PENDING) or STATUS_ORDER_PENDING).strip()
            crew = str(pick(data, "班组", "维修班组", "crew", default="") or "").strip()
            title = str(pick(data, "标题", "工单标题", default="") or "").strip()

            basis = None
            embedded = pick(data, "basis", "依据", "原依据", "basis_data")
            basis_id = pick(data, "basis_id", "依据id", "供电依据id")
            if isinstance(embedded, dict) and embedded:
                bdata = merge_sample(embedded)
                try:
                    voltage = as_number(pick(bdata, "电压", "电池电压", "voltage", default=10), "电压")
                    power = as_number(pick(bdata, "功率", "太阳能板功率", "power", default=20), "功率")
                    v_th = as_number(pick(bdata, "电压阈值", "voltage_threshold", default=DEFAULT_VOLTAGE_THRESHOLD), "电压阈值")
                    p_th = as_number(pick(bdata, "功率阈值", "power_threshold", default=DEFAULT_POWER_THRESHOLD), "功率阈值")
                except FlowError as exc:
                    return fail(str(exc), "INVALID_READING")
                dec = judge_scope(voltage, power, v_th, p_th)
                basis = self._build_basis_row(
                    snap[BASIS], maintenance=maintenance, beacon=beacon, voltage=voltage, power=power,
                    v_th=v_th, p_th=p_th, decision=dec,
                    round_label=str(pick(bdata, "采样轮次", "轮次", default=data.get("采样轮次", "")) or ""),
                    operator=crew or str(pick(data, "办理人", default="") or ""),
                    remark="补录的既有供电检修依据",
                )
                snap[BASIS].append(basis)
                maintenance.setdefault("供电依据ids", []).append(basis["id"])
            elif basis_id is not None:
                basis = by_id(snap[BASIS], basis_id) or by_no(snap[BASIS], basis_id, "basis_no", "登记编号")

            snapshot = pick(data, "采用采样", "采样快照", "basis_snapshot", "snapshot")
            if not isinstance(snapshot, dict):
                if basis is not None:
                    snapshot = {
                        "采样轮次": basis.get("采样轮次", ""),
                        "电压": basis.get("电池电压"),
                        "功率": basis.get("太阳能板功率"),
                        "电压阈值": basis.get("电压阈值"),
                        "功率阈值": basis.get("功率阈值"),
                        "电压偏低": basis.get("电压偏低"),
                        "功率偏低": basis.get("功率偏低"),
                        "检修范围": basis.get("检修范围"),
                    }
                else:
                    snapshot = {}

            decision = {
                "scope_code": "joint" if "联合" in component else ("battery" if "电池" in component else "panel"),
                "components": ["电池", "面板"] if "联合" in component else [component],
                "component": component, "order_type": order_type,
                "scope_label": order_type,
                "voltage_low": bool(snapshot.get("电压偏低")), "power_low": bool(snapshot.get("功率偏低")),
            }
            order = self._build_order(
                snap[ORDERS], maintenance=maintenance, basis=basis, decision=decision,
                round_label=str(snapshot.get("采样轮次", "") or pick(data, "采样轮次", default="") or ""),
                source=str(pick(data, "创建来源", "来源", default="补录登记") or "补录登记"),
                status=status, crew=crew, title=title or None, snapshot_override=snapshot,
            )
            if status == STATUS_STARTED:
                order["开工时间"] = str(pick(data, "开工时间", "started_at", default=now_text()) or now_text())
                order["开工确认人"] = str(pick(data, "开工确认人", "确认人", default=crew or "现场员") or "现场员")
                add_event(order, "开工（补录）", f"工单已开工，班组：{crew or '未登记'}；保留原依据与原检查范围")
            snap[ORDERS].append(order)
            maintenance.setdefault("工单ids", []).append(order["id"])
            add_event(maintenance, "检查工单登记", f"{order['order_no']} {order['部件']}检查，状态 {status}")

            return {
                "ok": True,
                "message": f"检查工单 {order['order_no']} 已登记（{order['status']}，{order['工单类型']}），"
                           f"原依据快照已保留",
                "order": order,
                "basis": basis,
                "maintenance": maintenance,
            }

    # ===== 隔离凭证：签署 / 重办 ===========================================

    def sign_isolation(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = raw or {}
        with store.edit_many(FLOW_MODULES) as snap:
            maintenance = self._resolve_maintenance(snap, data)
            if maintenance is None:
                return fail("未找到维修单：签署隔离需要 maintenance_id 或有效航标编号", "MAINTENANCE_NOT_FOUND")
            beacon = self._infer_beacon(snap, maintenance, data)
            signer = str(pick(data, "签署人", "现场员", "signer", "signer_name", "operator",
                              "办理人", default="现场员") or "现场员").strip()
            cert_type = str(pick(data, "隔离类型", "凭证类型", "kind", default="通用隔离") or "通用隔离").strip()
            remark = str(pick(data, "备注", "说明", "remark", default="") or "").strip()
            restored = bool(maintenance.get("power_restored"))

            cert = self._build_cert(
                snap[ISOLATION], maintenance=maintenance, beacon=beacon,
                cert_type=cert_type, signer=signer, remark=remark, restored=restored,
            )
            snap[ISOLATION].append(cert)
            maintenance.setdefault("隔离凭证ids", []).append(cert["id"])
            if maintenance.get("flow_status") in (None, "待受理"):
                maintenance["flow_status"] = "待开工"
            add_event(maintenance, "隔离签署",
                      f"{signer} 签妥 {cert_type} 凭证 {cert['cert_no']}（航标 {beacon}，"
                      f"{'已复电' if restored else '未复电'}状态）；隔离不代替部件开工确认")
            return {
                "ok": True,
                "message": f"{cert_type}凭证 {cert['cert_no']} 已由 {signer} 签妥，"
                           f"对航标 {beacon} 的本次未复电状态有效；它不能代替任何部件的开工确认",
                "isolation": cert,
                "maintenance": maintenance,
            }

    def reissue_isolation(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = raw or {}
        with store.edit_many(FLOW_MODULES) as snap:
            maintenance = self._resolve_maintenance(snap, data)
            if maintenance is None:
                return fail("未找到维修单：重办隔离需要 maintenance_id 或有效航标编号", "MAINTENANCE_NOT_FOUND")
            beacon = self._infer_beacon(snap, maintenance, data)

            old = self._resolve_cert(snap[ISOLATION], data, maintenance)
            signer = str(pick(data, "签署人", "重签人", "现场员", "signer", "operator",
                              default="现场员") or "现场员").strip()
            cert_type = str(pick(data, "隔离类型", "kind", default=(old or {}).get("隔离类型", "通用隔离")) or "通用隔离").strip()
            reason = str(pick(data, "重办原因", "原因", "reason", "remark", "备注",
                              default="面板班到船接手，按规程由现场员重新签办隔离") or "面板班到船接手，按规程由现场员重新签办隔离").strip()
            restored = bool(maintenance.get("power_restored"))

            new_cert = self._build_cert(
                snap[ISOLATION], maintenance=maintenance, beacon=beacon,
                cert_type=cert_type, signer=signer,
                remark=reason, restored=restored, previous=old,
            )
            snap[ISOLATION].append(new_cert)
            maintenance.setdefault("隔离凭证ids", []).append(new_cert["id"])

            if old is not None:
                old["status"] = CERT_SUPERSEDED
                old["替代凭证id"] = new_cert["id"]
                old["替代凭证号"] = new_cert["cert_no"]
                add_event(old, "隔离重办", f"由 {signer} 重新签办凭证 {new_cert['cert_no']} 替代；原因：{reason}")
            add_event(maintenance, "隔离重办",
                      f"现场员 {signer} 再签一次：新凭证 {new_cert['cert_no']}"
                      + (f"，原凭证 {old['cert_no']} 已替代" if old else "")
                      + f"；原因：{reason}")
            return {
                "ok": True,
                "message": f"隔离已重办：{signer} 重新签妥 {new_cert['cert_no']}"
                           + (f"，原凭证 {old['cert_no']} 已被替代" if old else "")
                           + "；面板班可凭新凭证走同一开工入口接手",
                "isolation": new_cert,
                "previous_isolation": old,
                "maintenance": maintenance,
                "path": "reissued",
            }

    # ===== 同一个开工入口：核验实际隔离凭据并受理部件开工 ===================

    def start_work(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = raw or {}
        with store.edit_many(FLOW_MODULES) as snap:
            return self._start_impl(snap, data, allow_reissue=False)

    def takeover(self, raw: dict[str, Any]) -> dict[str, Any]:
        """同一开工入口：凭证可接用则直接办理；缺/被替代且给了重签人则重办后办理。

        航标不一致、已复电两类硬拒绝不会因为重办而放行——重办也不能改变
        「同一航标本次未复电」这两个前提。
        """
        data = raw or {}
        with store.edit_many(FLOW_MODULES) as snap:
            probe = self._prepare_start(snap, data)
            if probe["error"] is not None:
                return probe["error"]
            maintenance, order, cert, basis = probe["ctx"]
            valid, code, message = self._validate_cert(maintenance, cert, order)
            if valid:
                path = "重办后办理" if cert.get("重办次数") else "接用直接办理"
                return self._do_start(snap, maintenance, order, cert, basis, data, path=path)
            reissue_signer = pick(data, "重签人", "重办签署人", "reissue_signer", "reissue_signer",
                                  "现场员再签", default=None)
            auto_reissue = bool(pick(data, "自动重办", "reissue", "auto_reissue", default=False))
            recoverable = code in (CODE_MISSING_CERT, CODE_SUPERSEDED, CODE_CERT_INVALID)
            if recoverable and (reissue_signer or auto_reissue):
                old = cert
                new_cert = self._build_cert(
                    snap[ISOLATION], maintenance=maintenance,
                    beacon=maintenance.get("航标编号") or beacon_of(data),
                    cert_type=str(pick(data, "隔离类型", "kind", default="通用隔离") or "通用隔离"),
                    signer=str(reissue_signer or "现场员"),
                    remark=str(pick(data, "重办原因", "备注", default="接替班到船，现场员重新签办隔离") or ""),
                    restored=bool(maintenance.get("power_restored")), previous=old if old else None,
                )
                snap[ISOLATION].append(new_cert)
                maintenance.setdefault("隔离凭证ids", []).append(new_cert["id"])
                if old is not None:
                    old["status"] = CERT_SUPERSEDED
                    old["替代凭证id"] = new_cert["id"]
                    old["替代凭证号"] = new_cert["cert_no"]
                    add_event(old, "隔离重办", f"开工入口触发重办，新凭证 {new_cert['cert_no']}")
                add_event(maintenance, "隔离重办",
                          f"开工入口按规程进入重办隔离，现场员 {new_cert['签署人']} 再签一次：{new_cert['cert_no']}")
                return self._do_start(snap, maintenance, order, new_cert, basis, data, path="重办后办理")
            return fail(
                message, code,
                maintenance=maintenance, order=order, isolation=cert,
                need_reissue=recoverable,
                hint="可由现场员重新签办隔离后再走同一开工入口，或使用同一航标未复电状态下的有效凭证接用",
            )

    # ===== 复电登记 =========================================================

    def register_restoration(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = raw or {}
        with store.edit_many(FLOW_MODULES) as snap:
            maintenance = self._resolve_maintenance(snap, data)
            beacon = beacon_of(data)
            targets: list[dict[str, Any]] = []
            if maintenance is not None:
                beacon = self._infer_beacon(snap, maintenance, data) or beacon
                targets.append(maintenance)
            if beacon:
                for m in snap[MAINT]:
                    if same_beacon(m.get("航标编号"), beacon) and m not in targets:
                        targets.append(m)
            if not targets:
                return fail("未找到要登记复电的维修单/航标（请提供 maintenance_id 或航标编号，如 B7）",
                            "MAINTENANCE_NOT_FOUND")
            at = now_text()
            operator = str(pick(data, "登记人", "操作员", "operator", default="") or "").strip()
            note = str(pick(data, "备注", "说明", "remark", default="") or "").strip()
            for m in targets:
                m["power_restored"] = True
                m["复电时间"] = at
                add_event(m, "登记复电", f"航标 {m.get('航标编号')} 已恢复供电" + (f"；{note}" if note else ""))
                for cert in snap[ISOLATION]:
                    if cert.get("维修单id") == m["id"] or same_beacon(cert.get("航标编号"), m.get("航标编号")):
                        cert["已复电"] = True
                        cert["复电时间"] = at
                        add_event(cert, "航标复电", "本次未复电隔离状态结束，该凭证不再对当前状态放行开工")
            return {
                "ok": True,
                "message": f"航标 {beacon or targets[0].get('航标编号')} 复电已登记；复电前签署的隔离凭证"
                           f"对当前复电状态一律不能放行开工",
                "maintenance": targets[0],
                "maintenances": targets,
            }

    # ===== 查询工作流全貌 ===================================================

    def flow_view(self, *, maintenance_id: Any = None, beacon: str | None = None) -> dict[str, Any]:
        maintenance = None
        if maintenance_id is not None:
            maintenance = by_id(store.rows(MAINT), maintenance_id) or by_no(
                store.rows(MAINT), maintenance_id, "登记编号")
        if maintenance is None and beacon:
            maintenance = self._find_maintenance_by_beacon(store.rows(MAINT), str(beacon))
        if maintenance is None and maintenance_id is None and not beacon:
            return fail("请提供 maintenance_id 或 beacon")
        mid = maintenance["id"] if maintenance else None
        mb = maintenance.get("航标编号") if maintenance else beacon
        bases = [b for b in store.rows(BASIS) if b.get("维修单id") == mid or same_beacon(b.get("航标编号"), mb)]
        orders = [o for o in store.rows(ORDERS) if o.get("维修单id") == mid or same_beacon(o.get("航标编号"), mb)]
        certs = [c for c in store.rows(ISOLATION) if c.get("维修单id") == mid or same_beacon(c.get("航标编号"), mb)]
        handovers = [h for h in store.rows(HANDOVER) if h.get("维修单id") == mid or same_beacon(h.get("航标编号"), mb)]
        for cert in certs:
            ok, code, message = self._validate_cert(maintenance or {"power_restored": False, "航标编号": mb}, cert)
            cert["当前可放行"] = ok
            cert["核验说明"] = "同一航标且本次未复电、凭证有效" if ok else message
        return {
            "ok": True,
            "maintenance": maintenance,
            "bases": bases,
            "orders": orders,
            "isolations": certs,
            "handovers": handovers,
            "rules": {
                "pair_sampling": "电压与功率必须取自同一次采样",
                "scope_rule": "只低一项只派对应部件，两项都低派联合检修",
                "started_orders_keep_basis": "已开工维修保留采用的采样和原检查范围",
                "isolation_scope": "隔离凭证只对同一航标的本次未复电状态有效，且不能代替部件开工确认",
            },
        }

    def overview(self) -> dict[str, Any]:
        maints = store.rows(MAINT)
        return {
            "ok": True,
            "counts": {
                "bases": len(store.rows(BASIS)),
                "orders": len(store.rows(ORDERS)),
                "started_orders": sum(1 for o in store.rows(ORDERS) if o.get("status") == STATUS_STARTED),
                "pending_orders": sum(1 for o in store.rows(ORDERS) if o.get("status") == STATUS_ORDER_PENDING),
                "isolations": len(store.rows(ISOLATION)),
                "handovers": len(store.rows(HANDOVER)),
                "restored_beacons": sorted({m.get("航标编号") for m in maints if m.get("power_restored") and m.get("航标编号")}),
            },
        }

    # ===== 内部实现（均在 edit_many 快照内运行） ============================

    def _start_impl(self, snap: dict[str, list[dict[str, Any]]], data: dict[str, Any], *, allow_reissue: bool) -> dict[str, Any]:
        prepared = self._prepare_start(snap, data)
        if prepared["error"] is not None:
            return prepared["error"]
        maintenance, order, cert, basis = prepared["ctx"]
        valid, code, message = self._validate_cert(maintenance, cert, order)
        if not valid:
            self._log_attempt(maintenance, order, cert, False, code, message)
            return fail(message, code, maintenance=maintenance, order=order, isolation=cert)
        if order.get("status") == STATUS_STARTED:
            message = f"工单 {order.get('order_no')} 已是开工状态（{order.get('班组','')}），无需重复开工；隔离凭据核验通过"
            self._log_attempt(maintenance, order, cert, False, CODE_ORDER_STARTED, message)
            return fail(message, CODE_ORDER_STARTED, maintenance=maintenance, order=order, isolation=cert)
        return self._do_start(snap, maintenance, order, cert, basis, data, path="接用直接办理" if not cert.get("重办次数") else "重办后办理")

    def _prepare_start(self, snap: dict[str, list[dict[str, Any]]], data: dict[str, Any]) -> dict[str, Any]:
        maintenance = self._resolve_maintenance(snap, data)
        if maintenance is None:
            return {"error": fail("开工受理需要有效维修单：请提供 maintenance_id 或航标编号", "MAINTENANCE_NOT_FOUND")}
        self._infer_beacon(snap, maintenance, data)
        order = self._resolve_order(snap[ORDERS], maintenance, data)
        if order is None:
            return {"error": fail(
                f"未找到维修单 {maintenance.get('登记编号') or maintenance.get('id')} 下可开工的部件工单"
                f"（部件：{pick(data, '部件', 'component', default='未指定')}）；请先由供电检修依据派工",
                CODE_ORDER_NOT_FOUND, maintenance=maintenance)}
        if order == "AMBIGUOUS":
            pending = [o for o in snap[ORDERS]
                       if o.get("维修单id") == maintenance["id"] and o.get("status") == STATUS_ORDER_PENDING]
            return {"error": fail(
                "该维修单下有多笔未开工工单，请在开工入口指定 order_id / 工单编号或部件",
                CODE_ORDER_AMBIGUOUS, maintenance=maintenance, orders=pending)}
        cert = self._resolve_cert(snap[ISOLATION], data, maintenance)
        basis = by_id(snap[BASIS], order.get("依据id")) if order.get("依据id") else None
        explicit_basis = pick(data, "basis_id", "依据id", "实际依据id")
        if explicit_basis is not None:
            pinned = by_id(snap[BASIS], explicit_basis) or by_no(
                snap[BASIS], explicit_basis, "basis_no", "登记编号")
            if pinned is not None:
                basis = pinned
        return {"ctx": (maintenance, order, cert, basis), "error": None}

    def _do_start(self, snap, maintenance, order, cert, basis, data, *, path: str) -> dict[str, Any]:
        at = now_text()
        crew = str(pick(data, "班组", "接用班组", "施工班组", "crew", "team",
                        default=order.get("班组") or "现场班组") or "现场班组").strip()
        operator = str(pick(data, "开工确认人", "确认人", "经办人", "operator",
                            default=crew) or crew).strip()
        note = str(pick(data, "交接说明", "交接备注", "handover_note", "remark", "备注", default="") or "").strip()

        snapshot = order.get("采用采样") if isinstance(order.get("采用采样"), dict) else {}
        basis_no = (basis or {}).get("basis_no") or order.get("依据编号") or "原依据"
        basis_detail = (basis or {}).get("判定说明") or self._snapshot_summary(snapshot, order.get("工单类型", ""))

        # 1) 部件开工确认（隔离凭证只作为核验凭据，开工状态在这里才改变）。
        order["status"] = STATUS_STARTED
        order["pending"] = False
        order["班组"] = crew
        order["开工时间"] = at
        order["开工确认人"] = operator
        order["隔离凭证id"] = cert["id"] if cert else None
        order["隔离凭证号"] = cert.get("cert_no") if cert else None
        add_event(order, "开工确认",
                  f"{crew} 经同一开工入口接手开工；核验隔离凭据 {cert.get('cert_no') if cert else '无'}；"
                  f"实际依据 {basis_no}：{basis_detail}")

        # 2) 隔离凭证登记接用（不改变其作为凭据的有效性判定前提）。
        if cert is not None:
            cert["status"] = CERT_IN_USE if cert.get("status") not in (CERT_SUPERSEDED, CERT_INVALID) else cert.get("status")
            cert["接用班组"] = crew
            cert["接用工单id"] = order["id"]
            cert["接用工单编号"] = order.get("order_no")
            cert["接用时间"] = at
            add_event(cert, "凭证接用", f"{crew} 在未复电状态下接用本凭证办理 {order.get('order_no')} 开工")

        # 3) 交接记录：必须注明实际依据。
        handover_rows = snap[HANDOVER]
        hid = next_id(handover_rows)
        handover_no = self._code(handover_rows, "handover_no", "HO", maintenance.get("航标编号", "B"))
        handover = {
            "id": hid,
            "handover_no": handover_no,
            "登记编号": handover_no,
            "status": "已交接",
            "pending": False,
            "abnormal": False,
            "航标编号": maintenance.get("航标编号") or order.get("航标编号"),
            "维修单id": maintenance["id"],
            "维修单编号": maintenance.get("登记编号", ""),
            "工单id": order["id"],
            "工单编号": order.get("order_no"),
            "部件": order.get("部件", ""),
            "工单类型": order.get("工单类型", ""),
            "交出方": (cert or {}).get("签署人", "现场员"),
            "接用班组": crew,
            "接班类型": "接替班",
            "隔离凭证id": cert["id"] if cert else None,
            "隔离凭证号": cert.get("cert_no") if cert else None,
            "办理路径": path,
            "实际依据id": (basis or {}).get("id") or order.get("依据id"),
            "实际依据编号": basis_no,
            "实际依据摘要": basis_detail,
            "交接说明": note or (
                f"{crew} 作为同一航标接替班，凭隔离凭证 {cert.get('cert_no') if cert else '—'} "
                f"（{path}）接手 {order.get('工单类型','部件检修')}；实际依据 {basis_no}：{basis_detail}"
            ),
            "记录人": operator,
            "交接时间": at,
            "事件": [{"时间": at, "事件": "班组交接", "明细": f"{crew} 接手 {order.get('order_no')}，路径：{path}"}],
        }
        handover_rows.append(handover)
        order["交接记录id"] = hid
        maintenance.setdefault("交接记录ids", []).append(hid)
        maintenance["flow_status"] = "检修中"
        maintenance["当前工单id"] = order["id"]
        maintenance["当前隔离凭证id"] = cert["id"] if cert else None
        add_event(maintenance, "面板班开工受理" if "面板" in str(order.get("部件")) else "部件开工受理",
                  f"{crew} 凭实际隔离凭据 {cert.get('cert_no') if cert else '—'} 受理 {order.get('order_no')} "
                  f"（{order.get('工单类型')}，路径 {path}）；交接记录 {handover_no} 注明实际依据 {basis_no}")
        self._log_attempt(maintenance, order, cert, True, None, f"开工受理成功：{crew}")

        return {
            "ok": True,
            "message": f"已以实际隔离凭据 {cert.get('cert_no') if cert else '—'} 受理 {crew} 的"
                       f"{order.get('工单类型','部件检修')}开工（工单 {order.get('order_no')}）；"
                       f"交接记录 {handover_no} 已注明实际依据 {basis_no}",
            "path": path,
            "order": order,
            "isolation": cert,
            "handover": handover,
            "basis": basis,
            "maintenance": maintenance,
        }

    def _validate_cert(self, maintenance: dict[str, Any], cert: dict[str, Any] | None,
                       order: dict[str, Any] | None = None) -> tuple[bool, str | None, str]:
        if cert is None:
            return False, CODE_MISSING_CERT, (
                "缺少隔离凭证：开工前必须重新打开维修单核验实际隔离凭据；"
                "隔离单只是安全凭据，不能代替某个部件的开工确认")
        beacon = maintenance.get("航标编号") or (order or {}).get("航标编号")
        cert_beacon = cert.get("航标编号")
        if beacon and cert_beacon and not same_beacon(beacon, cert_beacon):
            return False, CODE_BEACON_MISMATCH, (
                f"隔离凭证 {cert.get('cert_no')} 属于航标 {cert_beacon}，与维修单航标 {beacon} 不一致；"
                "隔离凭证只对同一航标的本次未复电状态有效，不能放行")
        if maintenance.get("power_restored") or cert.get("已复电"):
            restored_at = maintenance.get("复电时间") or cert.get("复电时间") or ""
            return False, CODE_POWER_RESTORED, (
                f"航标 {beacon or cert_beacon} 已登记复电（{restored_at}）；复电前签署的隔离凭证 "
                f"{cert.get('cert_no')} 仅对本次未复电状态有效，当前不能放行")
        if cert.get("status") == CERT_SUPERSEDED or cert.get("替代凭证id"):
            return False, CODE_SUPERSEDED, (
                f"隔离凭证 {cert.get('cert_no')} 已被重办凭证 {cert.get('替代凭证号') or cert.get('替代凭证id')} "
                "替代，请使用维修单上当前实际有效的隔离凭据")
        if cert.get("status") == CERT_INVALID:
            return False, CODE_CERT_INVALID, f"隔离凭证 {cert.get('cert_no')} 已失效：{cert.get('失效原因','')}"
        return True, None, ""

    # ===== 快照内构造与解析辅助 =============================================

    def _resolve_maintenance(self, snap: dict[str, list[dict[str, Any]]], data: dict[str, Any]) -> dict[str, Any] | None:
        rows = snap[MAINT]
        mid = pick(data, "maintenance_id", "维修单id", "维修记录id", "maintenanceId", "repair_id", "维修单")
        found = by_id(rows, mid)
        if found:
            return found
        mno = pick(data, "maintenance_no", "维修单编号", "maintenance_no", "维修记录编号")
        found = by_no(rows, mno, "登记编号", "维修单编号", "maintenance_no")
        if found:
            return found
        beacon = beacon_of(data)
        if beacon:
            return self._find_maintenance_by_beacon(rows, beacon)
        return None

    @staticmethod
    def _find_maintenance_by_beacon(rows: list[dict[str, Any]], beacon: str) -> dict[str, Any] | None:
        target = beacon.strip().upper()
        for row in rows:
            if str(row.get("航标编号", "")).strip().upper() == target:
                return row
        for row in rows:
            haystack = " ".join(str(row.get(key, "")) for key in
                                 ("维修内容", "登记编号", "负责人", "附注", "维修人员"))
            if target and target in haystack.upper():
                return row
        return None

    def _infer_beacon(self, snap: dict[str, list[dict[str, Any]]],
                      maintenance: dict[str, Any], data: dict[str, Any]) -> str:
        """补全维修单航标：显式字段 → 请求参数 → 关联产物 → 单据文本里的 B7 式编号。"""
        beacon = str(maintenance.get("航标编号") or "").strip() or beacon_of(data)
        if not beacon:
            mid = maintenance.get("id")
            for coll in (BASIS, ORDERS, ISOLATION):
                for row in snap.get(coll, []):
                    if row.get("维修单id") == mid and row.get("航标编号"):
                        beacon = str(row["航标编号"]).strip()
                        break
                if beacon:
                    break
        if not beacon:
            text = " ".join(str(maintenance.get(key, "")) for key in
                            ("维修内容", "登记编号", "附注", "维修人员", "负责人"))
            match = re.search(r"([A-Za-z]{1,8}\s?\d{1,4})", text)
            if match:
                beacon = match.group(1).replace(" ", "").upper()
        if beacon and not maintenance.get("航标编号"):
            maintenance["航标编号"] = beacon
        return beacon

    def _resolve_order(self, rows: list[dict[str, Any]], maintenance: dict[str, Any],
                       data: dict[str, Any]) -> dict[str, Any] | str | None:
        oid = pick(data, "order_id", "工单id", "repair_order_id", "orderId")
        order = by_id(rows, oid)
        if order and (order.get("维修单id") in (None, maintenance.get("id"))):
            return order
        ono = pick(data, "order_no", "工单编号", "工单号")
        order = by_no(rows, ono, "order_no", "登记编号")
        if order and (order.get("维修单id") in (None, maintenance.get("id"))):
            return order
        component = str(pick(data, "部件", "检查部件", "component", default="") or "").strip()
        candidates = [o for o in rows if o.get("维修单id") == maintenance.get("id")]
        if component:
            wanted = component
            matched = []
            for o in candidates:
                text = f"{o.get('部件','')} {o.get('工单类型','')} {o.get('标题','')}"
                if "联合" in wanted:
                    if "联合" in text or ("电池" in text and "面板" in text):
                        matched.append(o)
                elif wanted in text or self._component_alias(wanted) in text:
                    matched.append(o)
            candidates = matched
        pending = [o for o in candidates if o.get("status") == STATUS_ORDER_PENDING]
        if len(pending) == 1:
            return pending[0]
        if len(pending) > 1:
            return "AMBIGUOUS"
        if len(candidates) == 1:
            return candidates[0]
        return None

    @staticmethod
    def _component_alias(component: str) -> str:
        if "电池" in component:
            return "电池"
        if "面板" in component or "太阳能" in component:
            return "面板"
        return component

    def _resolve_cert(self, rows: list[dict[str, Any]], data: dict[str, Any],
                      maintenance: dict[str, Any]) -> dict[str, Any] | None:
        cid = pick(data, "isolation_id", "隔离凭证id", "隔离单id", "cert_id", "isolationId")
        cert = by_id(rows, cid)
        if cert:
            return cert
        cno = pick(data, "cert_no", "凭证号", "隔离凭证号", "隔离单号", "iso_no")
        cert = by_no(rows, cno, "cert_no", "登记编号")
        if cert:
            return cert
        beacon = maintenance.get("航标编号")
        related = [c for c in rows
                   if c.get("维修单id") == maintenance.get("id")
                   or (beacon and same_beacon(c.get("航标编号"), beacon))]
        effective = [c for c in related if c.get("status") not in (CERT_SUPERSEDED, CERT_INVALID)]
        pool = effective or related
        if not pool:
            return None
        return max(pool, key=lambda c: int(c.get("id", 0) or 0))

    @staticmethod
    def _code(rows: list[dict[str, Any]], field: str, prefix: str, beacon: str) -> str:
        seq = sum(1 for row in rows if str(row.get(field, "")).startswith(f"{prefix}-{beacon}-")) + 1
        return f"{prefix}-{beacon}-{seq:03d}"

    def _build_maintenance(self, rows, *, beacon, round_label, decision, operator, remark, sample_time):
        mid = next_id(rows)
        scope = decision.get("scope_label", "")
        return {
            "id": mid,
            "status": "草稿",
            "pending": True,
            "abnormal": bool(decision.get("voltage_low") or decision.get("power_low")),
            "维修日期": (sample_time or today_text())[:10],
            "维修内容": f"{beacon} 供电检修：{scope}" + (f"（{round_label}）" if round_label else ""),
            "更换部件": "、".join(decision.get("components", [])) or "待判定",
            "航标编号": beacon,
            "维修人员": operator or "",
            "登记编号": f"MAIN-{beacon}-{mid:04d}",
            "负责人": operator or "",
            "附注": remark or "",
            "flow_status": "待受理",
            "power_restored": False,
            "复电时间": None,
            "供电依据ids": [],
            "工单ids": [],
            "隔离凭证ids": [],
            "交接记录ids": [],
            "流程事件": [],
        }

    def _build_power_sample(self, rows, *, beacon, voltage, power, v_th, p_th, round_label,
                            sample_time, operator, basis_id, remark):
        pid = next_id(rows)
        return {
            "id": pid,
            "status": "已确认",
            "pending": False,
            "abnormal": voltage < v_th or power < p_th,
            "航标编号": beacon,
            "电池电压": integral_number(voltage),
            "太阳能板功率": integral_number(power),
            "检测日期": (sample_time or today_text())[:10],
            "登记编号": f"POWE-{beacon}-{pid:04d}",
            "负责人": operator or "",
            "附注": remark or (f"{round_label}同次采样，阈值 {integral_number(v_th)}V/{integral_number(p_th)}W"),
            "采样轮次": round_label,
            "电压阈值": integral_number(v_th),
            "功率阈值": integral_number(p_th),
            "同次采样": True,
            "供电依据id": basis_id,
        }

    def _build_basis_row(self, rows, *, maintenance, beacon, voltage, power, v_th, p_th,
                         decision, round_label, operator, remark):
        bid = next_id(rows)
        basis_no = self._code(rows, "basis_no", "BAS", beacon)
        summary = basis_summary(round_label=round_label, voltage=voltage, power=power,
                                voltage_threshold=v_th, power_threshold=p_th, decision=decision)
        return {
            "id": bid, "basis_no": basis_no, "登记编号": basis_no,
            "status": "已形成", "pending": False,
            "abnormal": bool(decision["voltage_low"] or decision["power_low"]),
            "航标编号": beacon, "采样轮次": round_label, "检测时间": now_text(),
            "电池电压": integral_number(voltage), "太阳能板功率": integral_number(power),
            "电压阈值": integral_number(v_th), "功率阈值": integral_number(p_th),
            "电压偏低": decision["voltage_low"], "功率偏低": decision["power_low"],
            "同次采样": True, "检修范围": decision["scope_label"],
            "范围代码": decision["scope_code"], "范围部件": decision["components"],
            "判定": decision, "判定说明": summary,
            "维修单id": maintenance["id"], "维修单编号": maintenance.get("登记编号", ""),
            "工单ids": [], "工单编号": [], "办理人": operator, "附注": remark,
            "创建时间": now_text(),
            "事件": [{"时间": now_text(), "事件": "供电检修依据形成（补录）", "明细": summary}],
        }

    def _build_order(self, rows, *, maintenance, basis, decision, round_label, source,
                     status, crew="", title=None, snapshot_override=None):
        oid = next_id(rows)
        component = decision.get("component") or "电池"
        order_type = decision.get("order_type") or self._order_type_for_component(component)
        if "联合" in component or decision.get("scope_code") == "joint":
            comp_code = "JNT"
        elif "面板" in component:
            comp_code = "PNL"
        else:
            comp_code = "BAT"
        order_no = self._code(rows, "order_no", "WO", f"{maintenance.get('航标编号') or 'B'}-{comp_code}")
        snapshot = snapshot_override
        if not isinstance(snapshot, dict) or not snapshot:
            snapshot = {
                "采样轮次": round_label,
                "电压": (basis or {}).get("电池电压"),
                "功率": (basis or {}).get("太阳能板功率"),
                "电压阈值": (basis or {}).get("电压阈值"),
                "功率阈值": (basis or {}).get("功率阈值"),
                "电压偏低": decision.get("voltage_low"),
                "功率偏低": decision.get("power_low"),
                "检修范围": order_type,
            }
        order = {
            "id": oid,
            "order_no": order_no,
            "登记编号": order_no,
            "status": status,
            "pending": status in (STATUS_ORDER_PENDING, "待受理"),
            "abnormal": False,
            "航标编号": maintenance.get("航标编号") or (basis or {}).get("航标编号", ""),
            "维修单id": maintenance["id"],
            "维修单编号": maintenance.get("登记编号", ""),
            "部件": component,
            "工单类型": order_type,
            "标题": title or f"{maintenance.get('航标编号') or ''} {order_type}"
                            + (f"（{round_label}依据）" if round_label else ""),
            "依据id": (basis or {}).get("id"),
            "依据编号": (basis or {}).get("basis_no"),
            "采用采样": snapshot,
            "检查范围": order_type,
            "班组": crew,
            "开工时间": None,
            "开工确认人": None,
            "隔离凭证id": None,
            "隔离凭证号": None,
            "交接记录id": None,
            "创建来源": source,
            "创建时间": now_text(),
            "事件": [{"时间": now_text(), "事件": "工单生成",
                      "明细": f"{source}：{order_type}，依据 {(basis or {}).get('basis_no', '无')}，状态 {status}"}],
        }
        return order

    def _build_cert(self, rows, *, maintenance, beacon, cert_type, signer, remark,
                    restored, previous=None):
        cid = next_id(rows)
        cert_no = self._code(rows, "cert_no", "ISO", beacon or "B")
        return {
            "id": cid,
            "cert_no": cert_no,
            "登记编号": cert_no,
            "status": CERT_VALID,
            "pending": False,
            "abnormal": False,
            "航标编号": beacon or maintenance.get("航标编号", ""),
            "维修单id": maintenance["id"],
            "维修单编号": maintenance.get("登记编号", ""),
            "隔离类型": cert_type,
            "签署人": signer,
            "签署时间": now_text(),
            "未复电": not restored,
            "已复电": bool(restored),
            "复电时间": maintenance.get("复电时间") if restored else None,
            "原凭证id": (previous or {}).get("id"),
            "重办自": (previous or {}).get("cert_no"),
            "重办次数": int((previous or {}).get("重办次数", 0) or 0) + (1 if previous else 0),
            "替代凭证id": None,
            "替代凭证号": None,
            "接用班组": None,
            "接用工单id": None,
            "接用工单编号": None,
            "接用时间": None,
            "签署备注": remark,
            "创建时间": now_text(),
            "事件": [{"时间": now_text(), "事件": "隔离凭证签署",
                      "明细": f"{signer} 签署{cert_type}；前提：同一航标本次未复电"}],
        }

    @staticmethod
    def _order_type_for_component(component: str) -> str:
        if "联合" in component or ("电池" in component and "面板" in component):
            return "联合检修"
        if "面板" in component or "太阳能" in component:
            return "面板检查"
        return "电池检查"

    @staticmethod
    def _snapshot_summary(snapshot: dict[str, Any], order_type: str) -> str:
        if not snapshot:
            return f"原检查范围：{order_type}"
        return (
            f"{snapshot.get('采样轮次', '') or '原采样'}同次采样："
            f"电压{snapshot.get('电压', '—')}V/阈值{snapshot.get('电压阈值', '—')}V，"
            f"功率{snapshot.get('功率', '—')}W/阈值{snapshot.get('功率阈值', '—')}W；"
            f"原检查范围：{snapshot.get('检修范围', order_type)}"
        )

    @staticmethod
    def _basis_message(basis_no: str, decision: dict[str, Any], orders: list[dict[str, Any]],
                        created_maint: bool) -> str:
        if decision["scope_code"] == "normal":
            return f"供电检修依据 {basis_no} 已形成：{decision['scope_label']}，不派发部件工单"
        order_desc = "、".join(f"{o['order_no']}（{o['工单类型']}）" for o in orders)
        maint_tail = "已自动建立待受理维修单；" if created_maint else ""
        return (f"供电检修依据 {basis_no} 已形成（{decision['scope_label']}）："
                f"按同次成对读数判定，{maint_tail}已派发 {order_desc}，工单未开工，"
                f"等待班组凭实际隔离凭据经同一开工入口确认开工")

    @staticmethod
    def _log_attempt(maintenance: dict[str, Any], order: dict[str, Any] | None,
                     cert: dict[str, Any] | None, ok: bool, code: str | None, message: str) -> None:
        maintenance.setdefault("开工核验记录", []).append({
            "时间": now_text(),
            "工单id": (order or {}).get("id"),
            "工单编号": (order or {}).get("order_no"),
            "隔离凭证id": (cert or {}).get("id"),
            "隔离凭证号": (cert or {}).get("cert_no"),
            "放行": ok,
            "核验码": code,
            "说明": message,
        })


repair_flow = RepairFlowService()
