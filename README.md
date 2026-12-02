# 航标巡检调度中心

接收巡检任务请求，分配可过期的航道巡检租约并核对完成回执与设备状态上报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 航标登记 | `beacon` | 航标 | 航标编号、航标类型、安装位置 |
| 航段划分 | `waterway` | 航段 | 航段名称、起点坐标、终点坐标 |
| 巡检路线 | `route` | 巡检路线 | 路线名称、包含航段、巡检周期 |
| 巡检排期 | `schedule` | 巡检排期 | 计划日期、巡检路线、船员班组 |
| 船员档案 | `crew` | 船员 | 船员姓名、技术等级、证书编号 |
| 巡检报告 | `inspection` | 巡检报告 | 报告日期、巡检路线、巡检结果 |
| 维修记录 | `maintenance` | 维修记录 | 维修日期、维修内容、更换部件 |
| 故障上报 | `fault` | 故障上报 | 故障时间、故障现象、影响范围 |
| 备件管理 | `sparepart` | 备件 | 备件名称、规格型号、现有数量 |
| 气象记录 | `weather` | 气象记录 | 记录日期、风速风向、浪高等级 |
| 船舶轨迹 | `vessel` | 船舶轨迹 | 船舶名称、轨迹时间、途经航段 |
| 航行通告 | `notice` | 航行通告 | 通告编号、发布单位、发布时间 |
| 灯光检测 | `light` | 灯光检测 | 检测日期、光强读数、闪烁频率 |
| 电源状态 | `power` | 电源状态 | 航标编号、电池电压、太阳能板功率 |
| 信号测试 | `signal` | 信号测试 | 测试时间、信号频率、信号强度 |
| 浮标定位 | `position` | 浮标定位 | 浮标编号、当前经度、当前纬度 |
| 塔台巡检 | `tower` | 塔台巡检 | 塔台编号、结构评估、防腐状态 |
| 电池日志 | `battery` | 电池日志 | 电池编号、安装日期、预期寿命 |
| 太阳能板 | `panel` | 太阳能板 | 板体编号、额定功率、清洁日期 |
| 通信检查 | `commcheck` | 通信检查 | 检查时间、通信设备、信号质量 |

## 供电检修闭环（B7 剧情）

电源状态已有电压与太阳能板功率，新增「供电检修办理」入口：办理时可填写
**电压阈值、功率阈值**（B7 用 11V / 15W），电压与功率必须取自**同一次采样**
（一次提交成对读数），由 `app/services/repair_flow.py` 的纯规则 `judge_scope`
判定检修范围并串起维修单、部件工单、隔离凭证、交接记录：

- 只低一项只派对应部件：首测 `10V/20W` → 仅电压低 → 生成**电池检查**工单（未开工）；
  复测 `12V/10W` → 仅功率低 → 生成**面板检查**工单（未开工）。
- 两项都低才派**联合检修**；两项都不低不派工。
- 每笔工单固化生成它的采样与检查范围；**已开工**的电池检查保留原依据，
  新依据只更新维修单上关联的**未开工**单的依据索引与事件。
- 现场员在维修单签署 B7 **通用隔离**凭证；签署隔离不会代替部件开工确认。
- 隔离凭证只对**同一航标、本次未复电**状态有效：同航标接替班未复电时可
  接用直接开工，也可由现场员**重办隔离**（再签一次）后开工；面板班走
  **同一个开工入口**（`/takeover` 或 `/start`），交接记录注明实际依据
  （复测 12V/10W → 面板检查）。
- 登记 B7 **复电**后，复电前的隔离与 **B8 的隔离**（航标不一致）开工核验
  均返回 `ok:false` 与核验码（`POWER_RESTORED` / `ISOLATION_BEACON_MISMATCH` 等），
  工单保持未开工。

前端入口：侧边栏「供电检修闭环」（`/repair-flow`，`RepairFlowView.vue`），
电源状态 / 维修记录工作台页头也有跳转按钮；页面内含阈值办理表单、维修单
工作流聚合（依据 / 工单 / 隔离 / 交接）、签署 / 重办 / 开工 / 复电弹窗与
统一接手入口。

后端接口（业务判断全部在服务层，路由只透传；规则拒绝统一返回
`200 + {"ok": false, "message", "code"}`）：

| 用途 | 主路径 | 兼容别名 / 通用动作 |
| --- | --- | --- |
| 阈值 + 同次采样办理 | `POST /api/power/repair-basis` | `/api/power/basis`、`/api/power/evaluate`、`/api/repair-flow/basis`、`/api/repair/basis`；`POST /api/power/{id}/actions` `{action:"供电检修办理", values:{...}}` |
| 补录检查工单（含原依据） | `POST /api/repair-flow/orders` | `/api/repair/orders` |
| 签署通用隔离 | `POST /api/maintenance/{id}/isolation/sign` | `/api/repair-flow/isolation/sign`、`/api/repair/isolation/sign`；维修单动作 `签署隔离` |
| 重办隔离 | `POST /api/maintenance/{id}/isolation/reissue` | `/api/repair-flow/isolation/reissue`、`/api/repair/isolation/reissue`；动作 `重办隔离` |
| 部件开工核验 | `POST /api/maintenance/{id}/start` | `/api/repair-flow/start`、`/api/repair/start`；动作 `开工`（带 `order_id/班组/isolation_id`） |
| 同一开工入口（可重办） | `POST /api/maintenance/{id}/takeover` | `/api/repair-flow/takeover`、`/api/repair/takeover`；动作 `接手`，`reissue_signer` 非空时自动重办 |
| 登记复电 | `POST /api/maintenance/{id}/restore` | `/api/repair-flow/restore`、`/api/repair/restore`；动作 `登记复电` |
| 维修单工作流全貌 | `GET /api/maintenance/{id}/flow` | `GET /api/repair-flow/by-beacon/{beacon}`、`GET /api/repair/by-beacon/{beacon}` |

闭环产物同时注册为通用模块，可经 `GET /api/repair_basis`、
`/api/repair_order`、`/api/isolation`、`/api/handover` 查询；
`GET /api/repair-flow/overview/summary` 返回计数。

端到端验收脚本（标准库，按 B7 剧情断言 50 项规则）：

```bash
cd backend
WORKBENCH_DB=/tmp/wb_verify.sqlite3 .venv/bin/uvicorn app.main:app --port 8012 &
python3 /workspace/scripts/verify_b7_flow.py http://127.0.0.1:8012
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
