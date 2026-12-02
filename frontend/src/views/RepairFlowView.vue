<template>
  <section class="page repair-flow-page" data-testid="repair-flow-page">
    <header class="page-head">
      <div>
        <h2>供电检修闭环</h2>
        <p class="page-desc">
          用可填阈值对同一次采样的电压 / 功率成对读数判定检修范围，形成供电检修依据；
          维修单凭实际隔离凭据受理班组开工，交接记录注明实际依据。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" data-testid="goto-power-workbench" to="/power">电源状态台账</RouterLink>
        <RouterLink class="btn primary" data-testid="goto-b7" :to="'/repair-flow?beacon=B7'">查看 B7 工作流</RouterLink>
      </div>
    </header>

    <div class="rule-strip">
      <span v-for="rule in ruleTexts" :key="rule" class="rule-chip">{{ rule }}</span>
    </div>

    <!-- 办理入口：可填阈值 + 同次采样成对读数 -->
    <form class="flow-card" data-testid="basis-entry" @submit.prevent="submitBasis">
      <h3>① 供电检修办理入口（阈值可填，电压与功率须为同一次采样）</h3>
      <div class="form-grid">
        <label class="create-field">
          <span>航标编号 *</span>
          <input v-model="basisForm.beacon" data-testid="basis-beacon" placeholder="如 B7" required />
        </label>
        <label class="create-field">
          <span>采样轮次</span>
          <select v-model="basisForm.round" data-testid="basis-round">
            <option value="首测">首测</option>
            <option value="复测">复测</option>
            <option value="补测">补测</option>
            <option value="常规采样">常规采样</option>
          </select>
        </label>
        <label class="create-field">
          <span>电压阈值 (V) *</span>
          <input v-model="basisForm.voltageThreshold" type="number" step="0.1"
                 data-testid="basis-voltage-threshold" placeholder="11" required />
        </label>
        <label class="create-field">
          <span>功率阈值 (W) *</span>
          <input v-model="basisForm.powerThreshold" type="number" step="0.1"
                 data-testid="basis-power-threshold" placeholder="15" required />
        </label>
        <label class="create-field">
          <span>本次采样电压 (V) *</span>
          <input v-model="basisForm.voltage" type="number" step="0.1"
                 data-testid="basis-voltage" placeholder="首测 10 / 复测 12" required />
        </label>
        <label class="create-field">
          <span>本次采样功率 (W) *</span>
          <input v-model="basisForm.power" type="number" step="0.1"
                 data-testid="basis-power" placeholder="首测 20 / 复测 10" required />
        </label>
        <label class="create-field">
          <span>办理人</span>
          <input v-model="basisForm.operator" data-testid="basis-operator" placeholder="电源班" />
        </label>
        <label class="create-field">
          <span>关联维修单 ID（留空按航标匹配）</span>
          <input v-model="basisForm.maintenanceId" type="number"
                 data-testid="basis-maintenance-id" placeholder="自动匹配 B7 维修单" />
        </label>
        <label class="create-field form-wide">
          <span>备注</span>
          <input v-model="basisForm.remark" data-testid="basis-remark" placeholder="采样说明" />
        </label>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="fill-b7-first" @click="fillB7First">填入 B7 首测（11V / 15W，10V / 20W）</button>
        <button class="btn primary" type="submit" data-testid="submit-basis" :disabled="busy">
          {{ busy ? '办理中…' : '形成依据并派发工单' }}
        </button>
      </div>
      <p v-if="basisResult" class="result-line" :class="basisResult.ok ? 'ok-text' : 'error-text'"
         data-testid="basis-result">{{ basisResult.message }}</p>
    </form>

    <!-- 工作流查询 -->
    <form class="filter-bar flow-query" @submit.prevent="loadFlow()">
      <label class="filter-item">
        <span>航标编号 / 维修单 ID</span>
        <input v-model="queryKey" data-testid="flow-query-key" placeholder="如 B7 或维修单 id" />
      </label>
      <button class="btn primary" data-testid="query-flow" type="submit">重新打开维修单查实际凭据</button>
    </form>

    <div v-if="flow && flow.maintenance" class="flow-card" data-testid="flow-detail">
      <div class="maint-banner">
        <div>
          <strong data-testid="maint-no">{{ cell(flow.maintenance, '登记编号') }}</strong>
          <span class="badge">{{ cell(flow.maintenance, '航标编号') }}</span>
          <span class="badge">{{ cell(flow.maintenance, 'flow_status') || '待受理' }}</span>
          <span class="badge" :class="flow.maintenance.power_restored ? 'badge-danger' : 'badge-ok'">
            {{ flow.maintenance.power_restored ? `已复电 ${cell(flow.maintenance, '复电时间')}` : '未复电' }}
          </span>
        </div>
        <div class="page-actions">
          <button class="btn" data-testid="btn-sign-isolation" type="button"
                  @click="openModal('sign')">现场员签署通用隔离</button>
          <button class="btn" data-testid="btn-restore" type="button"
                  @click="openModal('restore')">登记复电</button>
        </div>
      </div>

      <h3>供电检修依据（{{ flow.bases.length }}）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>依据编号</th><th>轮次</th><th>电压/阈值</th><th>功率/阈值</th><th>判定范围</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="b in flow.bases" :key="String(b.id)" :data-testid="`basis-row-${b.id}`">
              <td>{{ cell(b, 'basis_no') }}</td>
              <td>{{ cell(b, '采样轮次') || '—' }}</td>
              <td>{{ cell(b, '电池电压') }} / {{ cell(b, '电压阈值') }} V
                <span :class="b.电压偏低 ? 'flag-low' : 'flag-ok'">{{ b.电压偏低 ? '偏低' : '正常' }}</span></td>
              <td>{{ cell(b, '太阳能板功率') }} / {{ cell(b, '功率阈值') }} W
                <span :class="b.功率偏低 ? 'flag-low' : 'flag-ok'">{{ b.功率偏低 ? '偏低' : '正常' }}</span></td>
              <td>{{ cell(b, '检修范围') }}</td>
              <td>{{ cell(b, '创建时间') || cell(b, '检测时间') }}</td>
            </tr>
            <tr v-if="!flow.bases.length"><td colspan="6" class="empty-state">暂无依据，请先用上方办理入口提交同次采样</td></tr>
          </tbody>
        </table>
      </div>

      <h3>部件检查 / 检修工单（{{ flow.orders.length }}）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>工单编号</th><th>部件 / 类型</th><th>状态</th><th>班组</th><th>采用的采样与原范围</th><th>隔离凭据</th><th>开工</th></tr></thead>
          <tbody>
            <tr v-for="o in flow.orders" :key="String(o.id)" :data-testid="`order-row-${o.id}`" :data-status="String(o.status)">
              <td>{{ cell(o, 'order_no') }}</td>
              <td>{{ cell(o, '部件') }} · {{ cell(o, '工单类型') }}<br /><small>{{ cell(o, '标题') }}</small></td>
              <td><span class="badge" :class="orderBadgeClass(o.status)">{{ cell(o, 'status') }}</span></td>
              <td>{{ cell(o, '班组') || '—' }}</td>
              <td class="snapshot-cell">{{ snapshotText(o) }}</td>
              <td>{{ cell(o, '隔离凭证号') || '—' }}</td>
              <td class="row-actions">
                <button v-if="o.status === '未开工'" class="link" :data-testid="`start-order-${o.id}`"
                        type="button" @click="openStartModal(o)">开工受理</button>
                <span v-else class="muted">已确认开工</span>
              </td>
            </tr>
            <tr v-if="!flow.orders.length"><td colspan="7" class="empty-state">暂无工单</td></tr>
          </tbody>
        </table>
      </div>

      <h3>隔离凭证（{{ flow.isolations.length }}）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>凭证号</th><th>航标</th><th>类型</th><th>签署人/时间</th><th>状态</th><th>接用班组</th><th>当前可放行</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="c in flow.isolations" :key="String(c.id)" :data-testid="`cert-row-${c.id}`">
              <td>{{ cell(c, 'cert_no') }}</td>
              <td>{{ cell(c, '航标编号') }}</td>
              <td>{{ cell(c, '隔离类型') }}</td>
              <td>{{ cell(c, '签署人') }}<br /><small>{{ cell(c, '签署时间') }}</small></td>
              <td><span class="badge" :class="certBadgeClass(c.status)">{{ cell(c, 'status') }}</span>
                <small v-if="cell(c, '替代凭证号')">→ {{ cell(c, '替代凭证号') }}</small></td>
              <td>{{ cell(c, '接用班组') || '—' }}</td>
              <td>
                <span class="badge" :class="c.当前可放行 ? 'badge-ok' : 'badge-danger'">
                  {{ c.当前可放行 ? '可放行' : '不可放行' }}
                </span>
              </td>
              <td class="row-actions">
                <button class="link" :data-testid="`reissue-cert-${c.id}`" type="button"
                        @click="openReissueModal(c)">重办隔离</button>
              </td>
            </tr>
            <tr v-if="!flow.isolations.length"><td colspan="8" class="empty-state">暂无隔离凭证；现场员签署后才能凭以开工</td></tr>
          </tbody>
        </table>
      </div>
      <p v-for="c in blockedCerts" :key="`hint-${c.id}`" class="error-text cert-hint">
        {{ cell(c, 'cert_no') }}：{{ c.核验说明 }}
      </p>

      <h3>交接记录（{{ flow.handovers.length }}）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>交接编号</th><th>工单</th><th>接用班组</th><th>办理路径</th><th>隔离凭证</th><th>实际依据</th><th>交接说明</th></tr></thead>
          <tbody>
            <tr v-for="h in flow.handovers" :key="String(h.id)" :data-testid="`handover-row-${h.id}`">
              <td>{{ cell(h, 'handover_no') }}</td>
              <td>{{ cell(h, '工单编号') }}（{{ cell(h, '部件') }}）</td>
              <td>{{ cell(h, '接用班组') }}</td>
              <td><span class="badge badge-ok">{{ cell(h, '办理路径') }}</span></td>
              <td>{{ cell(h, '隔离凭证号') }}</td>
              <td>{{ cell(h, '实际依据编号') }}<br /><small>{{ cell(h, '实际依据摘要') }}</small></td>
              <td class="snapshot-cell">{{ cell(h, '交接说明') }}</td>
            </tr>
            <tr v-if="!flow.handovers.length"><td colspan="7" class="empty-state">暂无交接记录；班组经开工入口接手后自动生成</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-else-if="flowLoading" class="flow-card"><p>正在读取维修单工作流…</p></div>
    <div v-else class="flow-card empty-flow" data-testid="flow-empty">
      <p>未找到「{{ queryKey }}」对应的维修单。可先在上方①办理入口提交 B7 首测，系统会按航标匹配/建立维修单与工单。</p>
    </div>

    <!-- 同一个开工入口：直接办理或进入重办隔离 -->
    <form class="flow-card" data-testid="takeover-entry" @submit.prevent="submitTakeover">
      <h3>② 同一个开工入口（面板班 / 电池班 / 接替班通用）</h3>
      <div class="form-grid">
        <label class="create-field">
          <span>航标编号 / 维修单 ID</span>
          <input v-model="takeoverForm.key" data-testid="takeover-key" placeholder="B7" />
        </label>
        <label class="create-field">
          <span>开工工单</span>
          <select v-model="takeoverForm.orderId" data-testid="takeover-order">
            <option value="">按部件自动匹配唯一未开工单</option>
            <option v-for="o in pendingOrders" :key="String(o.id)" :value="String(o.id)">
              {{ cell(o, 'order_no') }} · {{ cell(o, '部件') }}（{{ cell(o, 'status') }}）
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>部件（未选工单时用于匹配）</span>
          <select v-model="takeoverForm.component" data-testid="takeover-component">
            <option value="">不指定</option>
            <option value="面板">面板</option>
            <option value="电池">电池</option>
            <option value="联合">联合检修</option>
          </select>
        </label>
        <label class="create-field">
          <span>接用班组</span>
          <input v-model="takeoverForm.crew" data-testid="takeover-crew" placeholder="面板班" />
        </label>
        <label class="create-field">
          <span>实际隔离凭证（留空则查维修单最新凭证）</span>
          <select v-model="takeoverForm.isolationId" data-testid="takeover-cert">
            <option value="">自动核验维修单实际凭据</option>
            <option v-for="c in flow?.isolations ?? []" :key="String(c.id)" :value="String(c.id)">
              {{ cell(c, 'cert_no') }} · {{ cell(c, '航标编号') }} · {{ cell(c, 'status') }}
              {{ c.当前可放行 === false ? '· 不可放行' : '' }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>现场员重签人（填写后凭证缺失/被替代时自动重办）</span>
          <input v-model="takeoverForm.reissueSigner" data-testid="takeover-reissue-signer" placeholder="现场员" />
        </label>
        <label class="create-field form-wide">
          <span>交接说明</span>
          <input v-model="takeoverForm.note" data-testid="takeover-note" placeholder="交接记录将注明实际依据" />
        </label>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="submit" data-testid="submit-takeover" :disabled="busy">
          {{ busy ? '办理中…' : '接手并受理开工' }}
        </button>
      </div>
      <p v-if="takeoverResult" class="result-line" :class="takeoverResult.ok ? 'ok-text' : 'error-text'"
         data-testid="takeover-result">{{ takeoverResult.message }}</p>
    </form>

    <!-- 通用操作弹窗：签署 / 重办 / 开工 / 复电 -->
    <div v-if="modal.kind" class="modal-backdrop" data-testid="flow-modal" @click.self="closeModal">
      <form class="modal" @submit.prevent="submitModal">
        <h3>{{ modalTitle }}</h3>
        <template v-if="modal.kind === 'sign'">
          <label class="create-field"><span>签署人（现场员）</span>
            <input v-model="modal.signer" data-testid="modal-signer" placeholder="现场员" /></label>
          <label class="create-field"><span>隔离类型</span>
            <input v-model="modal.certType" data-testid="modal-cert-type" value="通用隔离" /></label>
          <label class="create-field"><span>备注</span>
            <input v-model="modal.remark" data-testid="modal-remark" /></label>
        </template>
        <template v-else-if="modal.kind === 'reissue'">
          <p class="modal-hint">将替代凭证 {{ modal.certNo }}；重办隔离必须由现场员再签一次。</p>
          <label class="create-field"><span>再签现场员</span>
            <input v-model="modal.signer" data-testid="modal-reissue-signer" placeholder="现场员" /></label>
          <label class="create-field"><span>重办原因</span>
            <input v-model="modal.remark" data-testid="modal-reissue-reason"
                   placeholder="面板班这趟船已到，重新签办隔离" /></label>
        </template>
        <template v-else-if="modal.kind === 'start'">
          <p class="modal-hint">工单 {{ modal.orderNo }}（{{ modal.component }}）。隔离凭证只作核验，开工确认才改变工单状态。</p>
          <label class="create-field"><span>开工班组</span>
            <input v-model="modal.crew" data-testid="modal-start-crew" /></label>
          <label class="create-field"><span>隔离凭证</span>
            <select v-model="modal.certId" data-testid="modal-start-cert">
              <option value="">自动查维修单最新实际凭证</option>
              <option v-for="c in flow?.isolations ?? []" :key="String(c.id)" :value="String(c.id)">
                {{ cell(c, 'cert_no') }} · {{ cell(c, '航标编号') }} · {{ cell(c, 'status') }}
                {{ c.当前可放行 === false ? '· 不可放行' : '' }}
              </option>
            </select>
          </label>
          <label class="create-field"><span>开工确认人</span>
            <input v-model="modal.operator" data-testid="modal-start-operator" /></label>
          <label class="create-field"><span>交接说明</span>
            <input v-model="modal.remark" data-testid="modal-start-note" /></label>
        </template>
        <template v-else-if="modal.kind === 'restore'">
          <p class="modal-hint">登记后航标进入已复电状态；复电前的隔离凭证将不能再放行任何开工。</p>
          <label class="create-field"><span>登记人</span>
            <input v-model="modal.operator" data-testid="modal-restore-operator" placeholder="调度员" /></label>
          <label class="create-field"><span>备注</span>
            <input v-model="modal.remark" data-testid="modal-restore-note" /></label>
        </template>
        <p v-if="modal.message" class="result-line" :class="modal.ok ? 'ok-text' : 'error-text'"
           data-testid="modal-result">{{ modal.message }}</p>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="modal-cancel" @click="closeModal">取消</button>
          <button class="btn primary" type="submit" data-testid="modal-submit" :disabled="busy">确认办理</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  getFlowByBeacon,
  getMaintenanceFlow,
  registerRepairBasis,
  reissueIsolation,
  signIsolation,
  startOrder,
  takeover,
  registerRestoration,
  type FlowResult,
  type FlowView,
  type FlowArtifact,
} from '@/api/repair-flow'

const route = useRoute()

const ruleTexts = [
  '电压与功率必须取自同一次采样',
  '只低一项只派对应部件，两项都低才派联合检修',
  '已开工维修保留采用的采样和原检查范围',
  '隔离凭证仅限同一航标本次未复电状态，不能代替部件开工确认',
  '复电前的隔离与其他航标（如 B8）的隔离均不能放行',
]

const busy = ref(false)
const queryKey = ref(String(route.query.beacon ?? 'B7'))
const flow = ref<FlowView | null>(null)
const flowLoading = ref(false)
const basisResult = ref<FlowResult | null>(null)
const takeoverResult = ref<FlowResult | null>(null)

const basisForm = reactive({
  beacon: 'B7',
  round: '首测',
  voltageThreshold: '11',
  powerThreshold: '15',
  voltage: '10',
  power: '20',
  operator: '电源班',
  maintenanceId: '',
  remark: '',
})

const takeoverForm = reactive({
  key: 'B7',
  orderId: '',
  component: '',
  crew: '面板班',
  isolationId: '',
  reissueSigner: '现场员',
  note: '',
})

type ModalKind = 'sign' | 'reissue' | 'start' | 'restore' | null
const modal = reactive({
  kind: null as ModalKind,
  signer: '现场员',
  certType: '通用隔离',
  remark: '',
  operator: '',
  crew: '面板班',
  certId: '',
  orderId: '' as string | number,
  orderNo: '',
  component: '',
  certNo: '',
  certDbId: '' as string | number,
  message: '',
  ok: false,
})

const pendingOrders = computed<FlowArtifact[]>(() =>
  (flow.value?.orders ?? []).filter((o) => o.status === '未开工'),
)

const blockedCerts = computed<FlowArtifact[]>(() =>
  (flow.value?.isolations ?? []).filter((c) => c.当前可放行 === false),
)

const modalTitle = computed(() => ({
  sign: '现场员签署通用隔离',
  reissue: '重办隔离（现场员再签一次）',
  start: '部件开工受理（同一开工入口）',
  restore: '登记航标复电',
  null: '',
}[modal.kind ?? 'null'] ?? ''))

function cell(row: FlowArtifact | null | undefined, key: string): string {
  if (!row) return ''
  const value = row[key]
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) return value.join('、')
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>
    return String(v['检修范围'] ?? v['scope_label'] ?? JSON.stringify(value))
  }
  return String(value)
}

function snapshotText(order: FlowArtifact): string {
  const snap = order['采用采样']
  if (snap && typeof snap === 'object') {
    const s = snap as Record<string, unknown>
    return `${String(s['采样轮次'] ?? '原采样')}：${String(s['电压'] ?? '—')}V/阈值${String(s['电压阈值'] ?? '—')}，`
      + `${String(s['功率'] ?? '—')}W/阈值${String(s['功率阈值'] ?? '—')}；范围：${String(s['检修范围'] ?? order['检查范围'] ?? '')}`
  }
  return cell(order, '检查范围')
}

function orderBadgeClass(status: unknown): string {
  if (status === '已开工') return 'badge-running'
  if (status === '已完成') return 'badge-ok'
  if (status === '已撤回') return 'badge-danger'
  return 'badge-warn'
}

function certBadgeClass(status: unknown): string {
  if (status === '有效' || status === '已接用') return 'badge-ok'
  if (status === '已重办' || status === '已失效') return 'badge-danger'
  return 'badge-warn'
}

function fillB7First() {
  basisForm.beacon = 'B7'
  basisForm.round = '首测'
  basisForm.voltageThreshold = '11'
  basisForm.powerThreshold = '15'
  basisForm.voltage = '10'
  basisForm.power = '20'
}

async function loadFlow(key?: string) {
  const target = (key ?? queryKey.value).trim()
  if (!target) return
  queryKey.value = target
  flowLoading.value = true
  try {
    if (/^\d+$/.test(target)) {
      flow.value = await getMaintenanceFlow(Number(target))
    } else {
      flow.value = await getFlowByBeacon(target)
    }
    if (flow.value?.maintenance?.['航标编号']) {
      takeoverForm.key = String(flow.value.maintenance['航标编号'])
    } else {
      takeoverForm.key = target
    }
  } catch (error) {
    flow.value = null
    basisResult.value = { ok: false, message: error instanceof Error ? error.message : '工作流读取失败' }
  } finally {
    flowLoading.value = false
  }
}

async function submitBasis() {
  busy.value = true
  basisResult.value = null
  try {
    const payload: Record<string, unknown> = {
      航标编号: basisForm.beacon.trim(),
      采样轮次: basisForm.round,
      电压阈值: Number(basisForm.voltageThreshold),
      功率阈值: Number(basisForm.powerThreshold),
      电压: Number(basisForm.voltage),
      功率: Number(basisForm.power),
      办理人: basisForm.operator.trim(),
      备注: basisForm.remark.trim(),
    }
    if (basisForm.maintenanceId.trim()) payload.maintenance_id = Number(basisForm.maintenanceId)
    const result = await registerRepairBasis(payload)
    basisResult.value = result
    if (result.ok) {
      queryKey.value = basisForm.beacon.trim()
      await loadFlow(basisForm.beacon.trim())
    }
  } catch (error) {
    basisResult.value = { ok: false, message: error instanceof Error ? error.message : '办理失败' }
  } finally {
    busy.value = false
  }
}

function openModal(kind: Exclude<ModalKind, null>) {
  modal.kind = kind
  modal.message = ''
  modal.ok = false
  modal.certId = ''
  modal.orderId = ''
  modal.certDbId = ''
  if (kind === 'sign') {
    modal.signer = '现场员'
    modal.certType = '通用隔离'
    modal.remark = ''
    modal.operator = ''
  } else if (kind === 'restore') {
    modal.operator = '调度员'
    modal.remark = ''
  } else if (kind === 'reissue') {
    modal.signer = '现场员'
    modal.remark = '面板班这趟船已到，由现场员再签一次'
  } else if (kind === 'start') {
    modal.crew = '面板班'
    modal.operator = '面板班-组长'
    modal.remark = ''
  }
}

function openStartModal(order: FlowArtifact) {
  openModal('start')
  modal.orderId = order.id as number
  modal.orderNo = cell(order, 'order_no')
  modal.component = cell(order, '部件')
  modal.crew = cell(order, '部件').includes('面板') ? '面板班' : '电池班'
  modal.operator = `${modal.crew}-负责人`
}

function openReissueModal(cert: FlowArtifact) {
  openModal('reissue')
  modal.certDbId = cert.id as number
  modal.certNo = cell(cert, 'cert_no')
}

function closeModal() {
  modal.kind = null
  modal.message = ''
}

function currentTargetKey(): Record<string, unknown> {
  const key = queryKey.value.trim()
  if (/^\d+$/.test(key)) return { maintenance_id: Number(key) }
  return { 航标编号: key }
}

async function submitModal() {
  if (!modal.kind) return
  busy.value = true
  modal.message = ''
  try {
    let result: FlowResult
    if (modal.kind === 'sign') {
      result = await signIsolation({
        ...currentTargetKey(),
        签署人: modal.signer.trim() || '现场员',
        隔离类型: modal.certType.trim() || '通用隔离',
        备注: modal.remark.trim(),
      })
    } else if (modal.kind === 'reissue') {
      result = await reissueIsolation({
        ...currentTargetKey(),
        isolation_id: modal.certDbId || undefined,
        签署人: modal.signer.trim() || '现场员',
        备注: modal.remark.trim(),
      })
    } else if (modal.kind === 'start') {
      result = await startOrder({
        ...currentTargetKey(),
        order_id: modal.orderId || undefined,
        班组: modal.crew.trim(),
        开工确认人: modal.operator.trim(),
        isolation_id: modal.certId || undefined,
        交接说明: modal.remark.trim(),
      })
    } else {
      result = await registerRestoration({
        ...currentTargetKey(),
        登记人: modal.operator.trim(),
        备注: modal.remark.trim(),
      })
    }
    modal.message = result.message
    modal.ok = result.ok
    if (result.ok) {
      await loadFlow()
      if (modal.kind !== 'start') closeModal()
      else setTimeout(closeModal, 1200)
    }
  } catch (error) {
    modal.message = error instanceof Error ? error.message : '操作失败'
    modal.ok = false
  } finally {
    busy.value = false
  }
}

async function submitTakeover() {
  busy.value = true
  takeoverResult.value = null
  try {
    const key = takeoverForm.key.trim()
    const keyPayload: Record<string, unknown> = /^\d+$/.test(key)
      ? { maintenance_id: Number(key) }
      : { 航标编号: key }
    const payload: Record<string, unknown> = {
      ...keyPayload,
      班组: takeoverForm.crew.trim() || '现场班组',
      交接说明: takeoverForm.note.trim(),
    }
    if (takeoverForm.orderId) payload.order_id = Number(takeoverForm.orderId)
    if (takeoverForm.component) payload.部件 = takeoverForm.component
    if (takeoverForm.isolationId) payload.isolation_id = Number(takeoverForm.isolationId)
    if (takeoverForm.reissueSigner.trim()) payload.reissue_signer = takeoverForm.reissueSigner.trim()
    const result = await takeover(payload)
    takeoverResult.value = result
    if (result.ok) await loadFlow(key)
  } catch (error) {
    takeoverResult.value = { ok: false, message: error instanceof Error ? error.message : '接手办理失败' }
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void loadFlow()
})
</script>

<style scoped>
.repair-flow-page { max-width: 1280px; }
.rule-strip { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0 14px; }
.rule-chip { background: #eef4ff; border: 1px solid #c9daf8; color: #1d4ed8; border-radius: 999px;
  padding: 4px 12px; font-size: 12px; }
.flow-card { background: #fff; border: 1px solid var(--border); border-radius: 10px;
  padding: 16px 18px; margin-bottom: 16px; }
.flow-card h3 { font-size: 15px; margin: 14px 0 10px; }
.flow-card h3:first-child { margin-top: 0; }
.form-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px 14px; }
.form-wide { grid-column: 1 / -1; }
.form-grid .create-field { margin-bottom: 0; }
.form-grid input, .form-grid select { width: 100%; }
.flow-query { background: #fff; border: 1px solid var(--border); border-radius: 10px;
  padding: 12px 14px; margin-bottom: 16px; }
.maint-banner { display: flex; justify-content: space-between; align-items: center; gap: 12px;
  flex-wrap: wrap; padding: 10px 12px; background: #f8fafc; border: 1px solid var(--border);
  border-radius: 8px; margin-bottom: 6px; }
.maint-banner strong { font-size: 15px; margin-right: 8px; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px;
  background: #eef2f7; color: #334155; margin: 0 4px; white-space: nowrap; }
.badge-ok { background: #e7f6ec; color: #166534; }
.badge-danger { background: #fdecec; color: #b42318; }
.badge-warn { background: #fef3e2; color: #9a6700; }
.badge-running { background: #e8f0fe; color: #1d4ed8; }
.flag-low { color: #b42318; font-weight: 600; margin-left: 4px; }
.flag-ok { color: #166534; margin-left: 4px; }
.snapshot-cell { max-width: 320px; font-size: 12px; color: #475569; }
.result-line { margin: 10px 0 0; font-size: 13px; }
.ok-text { color: #166534; }
.error-text { color: #b42318; }
.cert-hint { margin: 6px 0 0; font-size: 12px; }
.muted { color: var(--muted); font-size: 12px; }
.empty-flow p { color: var(--muted); margin: 0; }
.modal-hint { font-size: 13px; color: var(--muted); background: #f8fafc; border-radius: 6px;
  padding: 8px 10px; margin: 0 0 12px; }
@media (max-width: 960px) { .form-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
