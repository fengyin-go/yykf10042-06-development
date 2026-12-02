"""供电检修闭环路由：可填阈值的供电检修办理入口，以及维修单上的
隔离签署 / 重办 / 同一开工入口 / 复电登记 / 交接查询。

业务判断全部在 app.services.repair_flow，这里只做参数透传。
业务规则不通过时统一返回 200 + {"ok": false, "message": ...}，
与既有 /api/{module}/{id}/actions 的 ActionResult 约定保持一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.services.repair_flow import repair_flow

router = APIRouter(prefix="/api", tags=["供电检修闭环"])


def _body(body: dict[str, Any] | None) -> dict[str, Any]:
    return body if isinstance(body, dict) else {}


# ===== 办理入口：可填电压/功率阈值 + 同一次采样成对读数 ======================

def _register_basis(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.register_basis(_body(body))


# 主路径 + 常见别名，保证不同调用习惯都能命中同一个规则引擎。
for _path in (
    "/power/repair-basis",
    "/power/basis",
    "/power/evaluate",
    "/power/rule-judge",
    "/power/repair",
    "/repair-flow/basis",
    "/repair-flow/register-basis",
    "/repair-basis",
):
    router.post(_path)(_register_basis)


# ===== 检查工单补录（构造「已开工电池检查保留原依据」等前置状态） ===========

def _register_order(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.register_order(_body(body))


for _path in ("/repair-flow/orders", "/repair-flow/register-order", "/repair-order/register"):
    router.post(_path)(_register_order)


# ===== 维修单路径式工作流（路径里带维修单 id） ==============================

@router.post("/maintenance/{maintenance_id}/isolation/sign")
def sign_maintenance_isolation(maintenance_id: int,
                               body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.sign_isolation({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/isolation/reissue")
def reissue_maintenance_isolation(maintenance_id: int,
                                  body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.reissue_isolation({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/isolation")
def sign_maintenance_isolation_alias(maintenance_id: int,
                                     body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.sign_isolation({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/start")
def start_maintenance_order(maintenance_id: int,
                            body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.start_work({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/takeover")
def takeover_maintenance(maintenance_id: int,
                         body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.takeover({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/restore")
def restore_maintenance_power(maintenance_id: int,
                              body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.register_restoration({**_body(body), "maintenance_id": maintenance_id})


@router.post("/maintenance/{maintenance_id}/restore-power")
def restore_maintenance_power_alias(maintenance_id: int,
                                    body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.register_restoration({**_body(body), "maintenance_id": maintenance_id})


@router.get("/maintenance/{maintenance_id}/flow")
def maintenance_flow(maintenance_id: int) -> dict[str, Any]:
    return repair_flow.flow_view(maintenance_id=maintenance_id)


# ===== 按航标 / 凭证操作的工作流路径（body 里带 beacon 或凭证号） ============

@router.post("/repair-flow/isolation/sign")
def sign_isolation(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.sign_isolation(_body(body))


@router.post("/repair-flow/isolation/reissue")
def reissue_isolation(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.reissue_isolation(_body(body))


@router.post("/repair-flow/start")
def start_work(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.start_work(_body(body))


@router.post("/repair-flow/takeover")
def takeover(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.takeover(_body(body))


@router.post("/repair-flow/restore")
def restore_power(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return repair_flow.register_restoration(_body(body))


@router.get("/repair-flow/by-beacon/{beacon}")
def flow_by_beacon(beacon: str) -> dict[str, Any]:
    return repair_flow.flow_view(beacon=beacon)


@router.get("/repair-flow/overview/summary")
def flow_overview() -> dict[str, Any]:
    return repair_flow.overview()


# ===== 另一组简洁别名：/api/repair/*（同样命中同一引擎） ==================

for _path in ("/repair/basis", "/repair/evaluate", "/repair/judge"):
    router.post(_path)(_register_basis)

router.post("/repair/orders")(_register_order)
router.post("/repair/isolation/sign")(sign_isolation)
router.post("/repair/isolation/reissue")(reissue_isolation)
router.post("/repair/start")(start_work)
router.post("/repair/takeover")(takeover)
router.post("/repair/restore")(restore_power)


@router.get("/repair/by-beacon/{beacon}")
def repair_by_beacon(beacon: str) -> dict[str, Any]:
    return repair_flow.flow_view(beacon=beacon)
