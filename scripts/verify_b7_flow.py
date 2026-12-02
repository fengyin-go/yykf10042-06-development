#!/usr/bin/env python3
"""B7 供电检修闭环端到端验收脚本（仅用标准库）。

用法：
    WORKBENCH_DB=/tmp/wb_verify.sqlite3 .venv/bin/python -m uvicorn app.main:app \
        --host 127.0.0.1 --port 8012 &
    python3 /workspace/scripts/verify_b7_flow.py http://127.0.0.1:8012

按任务书的 B7 剧情逐步调用真实 HTTP 接口，并断言每条业务规则：
成对采样、单项派部件/双低联合、已开工工单保留原依据、隔离接用与重办、
同一开工入口、交接注明实际依据、复电后旧隔离与 B8 隔离均不能放行。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8012"

passed = 0
failures: list[tuple[str, str]] = []


def call(method: str, path: str, body: dict | None = None, query: dict | None = None):
    url = BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"_raw": raw}


def check(name: str, condition: bool, detail: object = "") -> None:
    global passed
    if condition:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failures.append((name, str(detail)))
        print(f"  FAIL  {name} :: {detail}")


def jget(path: str, **query):
    status, payload = call("GET", path, query=query or None)
    assert status == 200, (path, status, payload)
    return payload


print(f"== 验收目标 {BASE} ==")

# 0. 健康检查 -------------------------------------------------------------
status, health = call("GET", "/api/health")
check("健康检查", status == 200 and health.get("ok") is True, health)

# 1. 建立 B7 / B8 维修单（走既有通用登记入口，带航标编号） -----------------
_, m7 = call("POST", "/api/maintenance", {"values": {
    "维修日期": "2026-12-02", "维修内容": "B7 航标供电维修单", "更换部件": "待判定",
    "航标编号": "B7", "维修人员": "现场员", "登记编号": "MAIN-B7-INIT", "负责人": "现场员"}})
m7_id = m7.get("entry", {}).get("id")
check("登记 B7 维修单", m7.get("ok") and m7_id, m7)

_, m8 = call("POST", "/api/maintenance", {"values": {
    "维修日期": "2026-12-02", "维修内容": "B8 航标供电维修单", "更换部件": "待判定",
    "航标编号": "B8", "维修人员": "现场员", "登记编号": "MAIN-B8-INIT", "负责人": "现场员"}})
m8_id = m8.get("entry", {}).get("id")
check("登记 B8 维修单", m8.get("ok") and m8_id, m8)

# 2. 另一笔已经开工的 B7 电池检查（带它自己的原采样依据，必须永久保留） ----
_, started_order = call("POST", "/api/repair-flow/orders", {
    "maintenance_id": m7_id, "航标编号": "B7", "部件": "电池",
    "标题": "B7 既有电池检查（开工在前）", "status": "已开工", "班组": "电池班",
    "办理人": "电池班",
    "basis": {"采样轮次": "早前采样", "电压": 9.6, "功率": 18,
              "电压阈值": 11, "功率阈值": 15},
})
check("补录已开工电池检查", started_order.get("ok"), started_order)
started_id = started_order.get("order", {}).get("id")
started_snapshot = json.dumps(started_order["order"]["采用采样"], ensure_ascii=False, sort_keys=True)

# 3. B8 的隔离凭证（负面对照物） ------------------------------------------
_, b8_sign = call("POST", "/api/repair-flow/isolation/sign",
                  {"maintenance_id": m8_id, "签署人": "现场员", "隔离类型": "通用隔离"})
check("签署 B8 隔离", b8_sign.get("ok"), b8_sign)
iso_b8 = b8_sign.get("isolation", {}).get("id")
iso_b8_no = b8_sign.get("isolation", {}).get("cert_no")

# 4. 首测 10V/20W，阈值 11V/15W → 仅电压低 → 只派电池检查 ----------------
_, first = call("POST", "/api/power/repair-basis", {
    "航标编号": "B7", "电压": 10, "功率": 20,
    "电压阈值": 11, "功率阈值": 15, "采样轮次": "首测", "办理人": "电源班"})
check("首测依据形成", first.get("ok"), first.get("message"))
check("首测判定仅电压低→电池", first.get("decision", {}).get("scope_code") == "battery",
      first.get("decision"))
check("首测只派 1 笔电池工单", len(first.get("orders", [])) == 1
      and first["orders"][0]["工单类型"] == "电池检查", first.get("orders"))
bat1 = first["orders"][0]
bat1_id = bat1["id"]
check("首测电池工单未开工", bat1["status"] == "未开工", bat1["status"])
basis_first_no = first["basis"]["basis_no"]
# 同次采样在电源状态留痕（一条记录同时含电压与功率）
power_rows = jget("/api/power", **{"航标编号": "B7", "size": 200})["items"]
paired = [r for r in power_rows if r.get("供电依据id") == first["basis"]["id"]]
check("电压功率同次采样留痕于电源状态", len(paired) == 1
      and paired[0].get("电池电压") == 10 and paired[0].get("太阳能板功率") == 20,
      paired)

# 5. 现场员在维修记录签妥 B7 通用隔离；签署不得开工任何部件 ----------------
_, sign1 = call("POST", f"/api/maintenance/{m7_id}/isolation/sign",
                {"签署人": "现场员", "隔离类型": "通用隔离"})
check("现场员签妥 B7 通用隔离", sign1.get("ok")
      and sign1["isolation"]["签署人"] == "现场员", sign1.get("message"))
iso1 = sign1["isolation"]["id"]
flow_after_sign = jget(f"/api/maintenance/{m7_id}/flow")
orders_by_id = {o["id"]: o for o in flow_after_sign["orders"]}
check("签隔离不代替开工：首测电池单仍未开工", orders_by_id[bat1_id]["status"] == "未开工")
check("签隔离不代替开工：既有电池单仍已开工", orders_by_id[started_id]["status"] == "已开工")

# 6. 复测 12V/10W → 仅功率低 → 只派面板检查 -------------------------------
_, retest = call("POST", "/api/power/basis", {  # 别名路径同样命中入口
    "航标编号": "B7", "电压": 12, "功率": 10,
    "电压阈值": 11, "功率阈值": 15, "采样轮次": "复测", "办理人": "电源班"})
check("复测依据形成（别名入口）", retest.get("ok"), retest.get("message"))
check("复测判定仅功率低→面板", retest.get("decision", {}).get("scope_code") == "panel",
      retest.get("decision"))
check("复测只派 1 笔面板工单", len(retest.get("orders", [])) == 1
      and retest["orders"][0]["工单类型"] == "面板检查", retest.get("orders"))
pan1 = retest["orders"][0]
pan1_id = pan1["id"]
basis_retest_no = retest["basis"]["basis_no"]

# 7. 已开工电池检查保留原依据；首测未开工电池单保留首测采样 ----------------
started_now = jget(f"/api/repair_order/{started_id}")
check("已开工电池检查保留原采样与范围",
      started_now.get("status") == "已开工"
      and json.dumps(started_now.get("采用采样"), ensure_ascii=False, sort_keys=True) == started_snapshot
      and started_now.get("检查范围") == "电池检查", started_now)
bat1_now = jget(f"/api/repair_order/{bat1_id}")
check("首测电池单仍未开工且采用 10/20 首测采样",
      bat1_now.get("status") == "未开工"
      and bat1_now.get("采用采样", {}).get("电压") == 10
      and bat1_now.get("采用采样", {}).get("功率") == 20, bat1_now)

# 8. 面板班到船，重办隔离需现场员再签一次 ----------------------------------
_, reissue = call("POST", f"/api/maintenance/{m7_id}/isolation/reissue",
                  {"isolation_id": iso1, "签署人": "现场员"})
check("重办隔离成功", reissue.get("ok"), reissue.get("message"))
iso2 = reissue["isolation"]
iso2_id, iso2_no = iso2["id"], iso2["cert_no"]
iso1_now = jget(f"/api/isolation/{iso1}")
check("原隔离凭证被重办凭证替代", iso1_now.get("status") == "已重办"
      and iso1_now.get("替代凭证号") == iso2_no, iso1_now)
check("新凭证由现场员再签", iso2.get("签署人") == "现场员" and iso2.get("重办次数") == 1, iso2)

# 9. 面板班用同一个开工入口接手，凭实际隔离凭据开工 ------------------------
_, start_panel = call("POST", f"/api/maintenance/{m7_id}/start", {
    "order_id": pan1_id, "班组": "面板班", "isolation_id": iso2_id,
    "开工确认人": "面板班-李班长", "交接说明": "面板班这趟船到，按复测实际依据接手面板检查"})
check("面板开工受理", start_panel.get("ok"), start_panel.get("message"))
check("开工路径=重办后办理", start_panel.get("path") == "重办后办理", start_panel.get("path"))
ho = start_panel.get("handover", {})
check("交接记录注明实际依据（复测 12V/10W→面板）",
      ho.get("实际依据编号") == basis_retest_no
      and "12" in ho.get("实际依据摘要", "") and "10" in ho.get("实际依据摘要", "")
      and "面板" in ho.get("实际依据摘要", ""), ho)
check("交接记录接用班组=面板班", ho.get("接用班组") == "面板班" and ho.get("隔离凭证号") == iso2_no, ho)
pan1_now = jget(f"/api/repair_order/{pan1_id}")
check("面板工单已开工并登记凭证/班组",
      pan1_now.get("status") == "已开工" and pan1_now.get("班组") == "面板班"
      and pan1_now.get("隔离凭证号") == iso2_no and pan1_now.get("交接记录id"), pan1_now)

# 10. 重新打开维修单查实际隔离凭据 -----------------------------------------
flow = jget(f"/api/maintenance/{m7_id}/flow")
cert_flags = {c["id"]: c for c in flow["isolations"]}
check("维修单工作流聚合：依据 3 条（含补录）/工单 3 笔/隔离 2 张/交接 1 条",
      len(flow["bases"]) >= 3 and len(flow["orders"]) == 3
      and len(flow["isolations"]) == 2 and len(flow["handovers"]) == 1,
      {k: len(flow[k]) for k in ("bases", "orders", "isolations", "handovers")})
check("复测凭证当前可放行（复电前）", cert_flags[iso2_id].get("当前可放行") is True,
      cert_flags[iso2_id])
m7_now = jget(f"/api/maintenance/{m7_id}")
check("维修单 flow_status=检修中 且关联齐全",
      m7_now.get("flow_status") == "检修中"
      and set(m7_now.get("工单ids", [])) == {started_id, bat1_id, pan1_id}
      and iso2_id in m7_now.get("隔离凭证ids", []), m7_now)

# 11. 登记 B7 复电，然后重试：复电前的隔离与 B8 的隔离均不能放行 -----------
_, restore = call("POST", f"/api/maintenance/{m7_id}/restore", {"登记人": "调度员"})
check("登记 B7 复电", restore.get("ok") and restore["maintenance"].get("power_restored") is True,
      restore.get("message"))

_, retry_old = call("POST", f"/api/maintenance/{m7_id}/start", {
    "order_id": bat1_id, "班组": "电池班", "isolation_id": iso2_id})
check("复电前 B7 隔离重试被拒(POWER_RESTORED)",
      retry_old.get("ok") is False and retry_old.get("code") == "POWER_RESTORED",
      retry_old.get("message"))
check("被拒后首测电池单仍未开工", jget(f"/api/repair_order/{bat1_id}").get("status") == "未开工")

_, retry_b8 = call("POST", f"/api/maintenance/{m7_id}/start", {
    "order_id": bat1_id, "班组": "电池班", "isolation_id": iso_b8})
check("B8 隔离放行 B7 被拒(BEACON_MISMATCH)",
      retry_b8.get("ok") is False and retry_b8.get("code") == "ISOLATION_BEACON_MISMATCH",
      retry_b8.get("message"))
check("B8 被拒后首测电池单仍未开工", jget(f"/api/repair_order/{bat1_id}").get("status") == "未开工")

_, retry_superseded = call("POST", f"/api/maintenance/{m7_id}/start", {
    "order_id": bat1_id, "班组": "电池班", "isolation_id": iso1})
check("旧凭证（已重办且复电）不放行", retry_superseded.get("ok") is False,
      retry_superseded.get("message"))

_, retry_nocert = call("POST", f"/api/maintenance/{m7_id}/start",
                       {"order_id": bat1_id, "班组": "电池班"})
check("维修单上有凭证时自动核验实际凭证（复电→拒绝）",
      retry_nocert.get("ok") is False and retry_nocert.get("code") == "POWER_RESTORED",
      retry_nocert.get("message"))

# 11b. 从未签署隔离的新航标：开工找不到任何隔离凭据 → MISSING 且不开工 ----
_, b15 = call("POST", "/api/power/repair-basis",
              {"航标编号": "B15", "电压": 10, "功率": 20, "电压阈值": 11, "功率阈值": 15})
b15_order = b15["orders"][0]["id"]
_, b15_start = call("POST", "/api/repair-flow/start",
                    {"航标编号": "B15", "order_id": b15_order, "班组": "电池班"})
check("无任何隔离凭证开工被拒(MISSING)且工单未开工",
      b15_start.get("ok") is False and b15_start.get("code") == "ISOLATION_MISSING"
      and jget(f"/api/repair_order/{b15_order}").get("status") == "未开工",
      b15_start.get("message"))

# 12. 规则矩阵：两项都低→联合检修；都不低→不派工；缺读数→拒绝 -------------
_, joint = call("POST", "/api/power/repair-basis",
                {"航标编号": "B10", "电压": 9, "功率": 14, "电压阈值": 11, "功率阈值": 15})
joint_order = joint.get("orders", [{}])[0]
check("两项都低派联合检修",
      joint.get("ok") and joint["decision"]["scope_code"] == "joint"
      and len(joint.get("orders", [])) == 1
      and joint_order.get("工单类型") == "联合检修"
      and joint_order.get("部件") == "电池、面板", joint.get("decision"))

_, normal = call("POST", "/api/power/repair-basis",
                 {"航标编号": "B11", "电压": 13, "功率": 20, "电压阈值": 11, "功率阈值": 15})
check("两项均达阈值不派工", normal.get("ok") and normal.get("orders") == []
      and normal["decision"]["scope_code"] == "normal", normal.get("decision"))

_, missing = call("POST", "/api/power/repair-basis",
                  {"航标编号": "B12", "电压": 10, "电压阈值": 11, "功率阈值": 15})
check("缺少功率读数（非同次成对）被拒", missing.get("ok") is False, missing)

_, badnum = call("POST", "/api/power/repair-basis",
                 {"航标编号": "B12", "电压": "abc", "功率": 10, "电压阈值": 11, "功率阈值": 15})
check("非数值读数被拒", badnum.get("ok") is False, badnum)

# 13. 接替班未复电时接用有效隔离直接办理（B9 路径） ------------------------
_, b9 = call("POST", "/api/power/repair-basis",
             {"航标编号": "B9", "电压": 10.5, "功率": 14.5, "电压阈值": 11, "功率阈值": 15,
              "采样轮次": "首测"})
b9_order = b9["orders"][0]["id"]
_, b9_sign = call("POST", "/api/repair-flow/isolation/sign", {"航标编号": "B9", "签署人": "现场员"})
b9_cert = b9_sign["isolation"]["id"]
_, b9_take = call("POST", "/api/repair-flow/takeover", {
    "航标编号": "B9", "order_id": b9_order, "班组": "电池接替班", "isolation_id": b9_cert})
check("同航标未复电接用隔离→直接办理",
      b9_take.get("ok") and b9_take.get("path") == "接用直接办理"
      and b9_take["handover"]["办理路径"] == "接用直接办理", b9_take.get("message"))

# 14. 同一开工入口在无有效凭证时按重办路径办理（B13） ----------------------
_, b13 = call("POST", "/api/power/repair-basis",
              {"航标编号": "B13", "电压": 9, "功率": 20, "电压阈值": 11, "功率阈值": 15})
b13_order = b13["orders"][0]["id"]
_, b13_take = call("POST", "/api/repair-flow/takeover", {
    "航标编号": "B13", "order_id": b13_order, "班组": "电池班", "reissue_signer": "现场员"})
check("开工入口触发重办隔离后办理",
      b13_take.get("ok") and b13_take.get("path") == "重办后办理"
      and b13_take["isolation"]["签署人"] == "现场员", b13_take.get("message"))

# 15. 通用动作接口兼容：电源记录上的「供电检修办理」动作带 values -----------
_, pcreate = call("POST", "/api/power", {"values": {
    "航标编号": "B14", "电池电压": "10", "太阳能板功率": "20", "检测日期": "2026-12-02"}})
p14_id = pcreate.get("entry", {}).get("id")
_, paction = call("POST", f"/api/power/{p14_id}/actions", {
    "action": "供电检修办理",
    "values": {"电压阈值": 11, "功率阈值": 15, "采样轮次": "首测"}})
check("通用动作接口驱动供电检修判定",
      paction.get("ok") and paction.get("entry", {}).get("检修范围") == "电池检查",
      paction)

# 16. 通用维修单动作「登记复电」也走闭环引擎 -------------------------------
_, m8_restore = call("POST", f"/api/maintenance/{m8_id}/actions", {"action": "登记复电"})
check("通用动作接口登记 B8 复电", m8_restore.get("ok"), m8_restore.get("message"))

# 17. 产物集合可经统一资源接口查询 ------------------------------------------
for module, min_total in (("repair_basis", 6), ("repair_order", 6),
                          ("isolation", 5), ("handover", 2)):
    page = jget(f"/api/{module}", size=200)
    check(f"GET /api/{module} 可查询（>= {min_total}）", page.get("total", 0) >= min_total,
          page.get("total"))
summary = jget("/api/repair-flow/overview/summary")
check("闭环汇总计数", summary.get("ok") is True and summary["counts"]["bases"] >= 6, summary)

print(f"\n== 结果：{passed} 通过，{len(failures)} 失败 ==")
if failures:
    for name, detail in failures:
        print(f"  - {name}: {detail}")
    sys.exit(1)
print("B7 供电检修闭环验收全部通过 ✅")
