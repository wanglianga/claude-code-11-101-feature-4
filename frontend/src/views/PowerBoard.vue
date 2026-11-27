<template>
  <div v-if="ov">
    <!-- 顶部提示 -->
    <div class="alert blue">
      <b>夜间临时供电（全部为虚构功率与开关模拟器，不做真实电气设计推断）。</b>
      启动命令会同时核验<b>当前连接</b>和<b>瞬时启动功率</b>，不会把设备运行功率总和当成所有时刻负载；
      切换电源前必须取得<b>旧源断开回执</b>与<b>新连接验收回执</b>，任一回执未知时不会让两个电源接到同一支路；
      照明/警示供电无法确认时，对应主任务不能继续作为开工依据。
    </div>

    <div class="grid cols-4" style="margin-bottom:16px">
      <div class="kpi"><div class="v" style="color:var(--green)">{{ inService }}</div><div class="k">在役电源（共 {{ ov.sources.length }} 台）</div></div>
      <div class="kpi"><div class="v" style="color:var(--amber)">{{ connectedBranches }}</div><div class="k">已确认接通支路</div></div>
      <div class="kpi"><div class="v" style="color:var(--red)">{{ activeFaults }}</div><div class="k">未排除故障</div></div>
      <div class="kpi"><div class="v" style="color:var(--purple)">{{ heldPermits }}</div><div class="k">供电受限主任务</div></div>
    </div>

    <div class="grid cols-2" style="align-items:start">
      <!-- 电源 -->
      <div class="card">
        <div class="card-title"><h3>🔌 电源（额定容量与瞬时负载）</h3>
          <span class="small muted">负载按“逐任务瞬时功率”计算</span></div>
        <div v-for="s in ov.sources" :key="s.id" class="src-card">
          <div class="row">
            <b class="mono">{{ s.code }}</b>
            <span class="small">{{ s.name }}</span>
            <span class="tag" :class="srcTag(s.status)">{{ s.status_label }}</span>
            <span class="spacer"></span>
            <span class="tag" :class="s.overload ? 'red' : 'blue'">
              {{ s.load_kw }} / {{ s.rated_kw }} kW
            </span>
          </div>
          <div class="bar"><div class="bar-fill" :style="{ width: barPct(s), background: s.overload ? 'var(--red)' : '#1d4ed8' }"></div></div>
          <div class="small muted" style="margin-top:4px">
            余量 {{ s.headroom_kw }} kW · 开关模拟：{{ simLabel(s.sim_mode) }}
            <span v-if="s.sim_drop_connect"> · 接通回执可丢失</span>
            <span v-if="s.sim_drop_disconnect"> · 断开回执可丢失</span>
          </div>
          <div class="pill-list" style="margin-top:6px">
            <span v-for="bd in s.breakdown" :key="bd.task_id" class="tag" :class="bd.stage==='启动峰值' ? 'amber' : 'green'" style="font-weight:500">
              {{ bd.task_name }} · {{ bd.instant_kw }}kW · {{ bd.stage }}
            </span>
            <span v-if="!s.breakdown.length" class="small muted">当前无负载</span>
          </div>
        </div>
      </div>

      <!-- 方案比较 -->
      <div class="card">
        <div class="card-title"><h3>⚖ 供电方式比较（题目算例）</h3></div>
        <p class="small muted" style="margin-top:0">
          两台发电机各 16kW；两台作业机各启动 8kW 持续 60s、稳态 4kW；照明合计 2kW。
        </p>
        <table class="tbl">
          <thead><tr><th>比较项</th><th>独立双电源</th><th>集中供电</th></tr></thead>
          <tbody>
            <tr><td>启动等待</td><td class="small">可并行启动，0s</td><td class="small">{{ ex.centralized.startup_wait_seconds }}s（前一台稳定后再启）</td></tr>
            <tr><td>在役电源 / 备用</td><td class="small">{{ ex.independent.sources_in_service }} / {{ ex.independent.spare_sources }}</td><td class="small">{{ ex.centralized.sources_in_service }} / {{ ex.centralized.spare_sources }}</td></tr>
            <tr><td>同时启动</td><td class="small" style="color:var(--green)">{{ ex.independent.per_source_peak_kw }}kW ≤ 16kW ✓</td><td class="small" style="color:var(--red)">{{ ex.centralized.simultaneous_peak_kw }}kW &gt; 16kW ✗</td></tr>
            <tr><td>错峰后峰值</td><td class="small">—</td><td class="small">首台 {{ ex.centralized.first_start_peak_kw }} → 次台 {{ ex.centralized.second_start_peak_kw }} → 稳态 {{ ex.centralized.stable_total_kw }}kW</td></tr>
            <tr><td>单源故障影响</td><td class="small">仅该电源所带 1 台机 + 1kW 照明</td><td class="small">两台机停 + 全部 2kW 照明灭，需人工切换</td></tr>
          </tbody>
        </table>
        <div class="row" style="margin-top:6px">
          <span class="tag blue">独立：故障影响小，多运行一台电源</span>
          <span class="tag amber">集中：省在役电源，须安排启动顺序</span>
        </div>
      </div>
    </div>

    <!-- 方案与工单 -->
    <div class="card">
      <div class="card-title"><h3>＋ 新建临时供电方案</h3>
        <span class="small muted">为某份已批准许可选择独立双电源或集中供电</span></div>
      <div class="row">
        <select class="input" style="max-width:280px" v-model.number="newPlan.permit_id">
          <option v-for="pp in creatablePermits" :key="pp.permit_id" :value="pp.permit_id">{{ pp.code }}</option>
        </select>
        <select class="input" style="max-width:200px" v-model="newPlan.strategy">
          <option value="independent">独立双电源（可并行启动）</option>
          <option value="centralized">集中供电（错峰启动）</option>
        </select>
        <button class="btn primary" :disabled="!newPlan.permit_id" @click="createPlan">生成方案（待申请）</button>
      </div>
    </div>

    <div v-for="p in ov.plans" :key="p.id" class="card">
      <div class="card-title">
        <div>
          <h3 style="display:inline">{{ p.code }} · {{ p.name }}</h3>
          <span class="tag dot" style="margin-left:8px" :class="planTag(p.status)">{{ p.status_label }}</span>
          <span class="tag" style="margin-left:6px">{{ p.strategy==='independent' ? '独立双电源' : '集中供电' }}</span>
        </div>
        <div class="row">
          <button v-if="p.status==='proposed'" class="btn sm primary" @click="applyPlan(p)">提交临时供电申请</button>
          <button v-if="p.status==='applied'" class="btn sm success" @click="approvePlan(p)">配电连接审批 → 生成电工工单</button>
          <button v-if="['approved','active'].includes(p.status)" class="btn sm danger" @click="deenergize(p)">整方案断电处置</button>
        </div>
      </div>

      <!-- 工单 -->
      <div class="alert" :class="pendingOrders(p).length ? 'amber' : 'green'">
        <b>现场电工任务：</b>
        <template v-if="pendingOrders(p).length">{{ pendingOrders(p).length }} 项待确认</template>
        <template v-else>无待办</template>
      </div>
      <div v-for="o in p.orders.filter(o => o.status==='pending')" :key="o.id" class="order-row">
        <span class="tag" :class="o.kind==='connect' ? 'blue' : 'amber'">{{ o.kind==='connect' ? '接线+送电' : '旧源断开' }}</span>
        <b class="mono small">{{ o.order_no }}</b>
        <span class="small">{{ o.branch_code }} → {{ o.source_code }}</span>
        <span class="spacer"></span>
        <button class="btn sm success" @click="confirmOrder(o)">电工确认</button>
        <button class="btn sm danger" @click="rejectOrder(o)">现场退回</button>
      </div>

      <!-- 用电任务 -->
      <table class="tbl" style="margin-top:8px">
        <thead><tr>
          <th>序号</th><th>用电任务</th><th>运行/启动</th><th>依赖支路</th><th>瞬时</th><th>状态</th><th>操作</th>
        </tr></thead>
        <tbody>
          <tr v-for="t in p.tasks" :key="t.id">
            <td class="num">{{ t.seq }}</td>
            <td><b>{{ t.name }}</b><div class="small muted">{{ t.kind==='machine' ? '作业机' : '照明' }}</div></td>
            <td class="small mono">{{ t.run_kw }}kW / {{ t.start_kw }}kW<span v-if="t.start_seconds"> · {{ t.start_seconds }}s</span></td>
            <td>
              <div v-for="b in t.branches" :key="b.branch_id" class="small">
                <span class="mono">{{ b.branch_code }}</span>
                <span class="tag" :class="branchTag(b.branch_status)">{{ b.branch_status_label }}</span>
                <span v-if="b.pending_switch==='disconnect_unknown'" class="tag red">断开未知</span>
              </div>
            </td>
            <td class="mono">{{ t.instant_kw }}kW</td>
            <td><span class="tag" :class="taskTag(t.status)">{{ t.status_label }}</span></td>
            <td>
              <div class="row" style="gap:4px">
                <button v-if="t.kind==='machine' && ['queued','stopped'].includes(t.status)" class="btn sm primary" @click="startTask(t)">申请启动</button>
                <button v-if="t.kind==='machine' && t.status==='starting'" class="btn sm amber" @click="cancelStartup(t)">启动中取消</button>
                <button v-if="['running','starting'].includes(t.status)" class="btn sm danger" @click="stopTask(t)">停机</button>
                <button v-if="['stopped','queued','planned'].includes(t.status)" class="btn sm" @click="resumeTask(t)">恢复</button>
              </div>
              <div v-if="t.note" class="small muted" style="max-width:220px">{{ t.note }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="grid cols-2" style="align-items:start">
      <!-- 支路 -->
      <div class="card">
        <div class="card-title"><h3>🔀 配电支路与切换</h3></div>
        <p class="small muted" style="margin-top:0">
          计划接线 / 已隔离 / 现场已接通 / 故障 为不同状态；同一时刻支路最多接一个已确认电源。
        </p>
        <table class="tbl">
          <thead><tr><th>支路</th><th>状态</th><th>当前电源</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="b in ov.branches" :key="b.id">
              <td><b class="mono small">{{ b.code }}</b><div class="small muted">{{ b.name }}</div></td>
              <td>
                <span class="tag" :class="branchTag(b.status)">{{ b.status_label }}</span>
                <span v-if="b.pending_switch" class="tag amber">{{ pendingSwitchLabel(b.pending_switch) }}</span>
              </td>
              <td class="small">{{ b.source_code || '—' }}<span v-if="b.target_source_code" class="muted">（目标 {{ b.target_source_code }}）</span></td>
              <td>
                <div class="row" style="gap:4px">
                  <button v-if="b.connected && !b.pending_switch" class="btn sm" @click="openSwitch(b)">切换电源</button>
                  <button v-if="b.pending_switch==='disconnect_unknown'" class="btn sm danger" @click="resolveUnknown(b, true)">复核旧源已断</button>
                  <button v-if="b.pending_switch==='disconnect_unknown'" class="btn sm" @click="resolveUnknown(b, false)">旧源仍带电</button>
                  <button v-if="b.connected" class="btn sm danger" @click="disconnectBranch(b)">断电</button>
                  <button v-if="b.status!=='fault'" class="btn sm amber" @click="faultBranch(b)">故障</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 故障 / 主任务 -->
      <div>
        <div class="card">
          <div class="card-title"><h3>⚠ 故障与主任务供电联动</h3></div>
          <div v-for="f in ov.faults.filter(f=>f.status==='active')" :key="f.id" class="alert red">
            <b>{{ f.code }}</b> {{ faultKind(f.kind) }} · {{ f.note }}
            <div class="small">影响任务：#{{ f.affected_task_ids.join(', #') }}；主任务：#{{ f.affected_permit_ids.join(', #') }}</div>
            <button class="btn sm success" style="margin-top:6px" @click="clearFault(f)">排除故障（须重新接线送电）</button>
          </div>
          <div v-if="!ov.faults.some(f=>f.status==='active')" class="muted small">当前无未排除故障。</div>

          <h4 style="margin:14px 0 6px">主任务开工依据</h4>
          <table class="tbl">
            <thead><tr><th>许可</th><th>供电受限</th><th>说明</th><th></th></tr></thead>
            <tbody>
              <tr v-for="pp in ov.permit_power" :key="pp.permit_id">
                <td><b class="mono small">{{ pp.code }}</b></td>
                <td><span class="tag" :class="pp.power_hold ? 'red' : 'green'">{{ pp.power_hold ? '受限' : '正常' }}</span></td>
                <td class="small" :style="{ color: pp.power_hold ? 'var(--red)' : 'var(--muted)' }">
                  {{ pp.power_hold ? pp.power_hold_reason : (pp.plans.length ? '照明已送电运行' : '无临时供电方案') }}
                </td>
                <td>
                  <button v-if="pp.power_hold" class="btn sm success" @click="confirmPowerReady(pp)">重新确认供电</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- 开关模拟器 -->
    <div class="grid cols-2" style="align-items:start">
      <div class="card">
        <div class="card-title"><h3>📡 开关模拟器</h3></div>
        <p class="small muted" style="margin-top:0">
          可设置电源开关行为、模拟接通/断开回执丢失、注入旧事务回执，验证互锁与幂等。
        </p>
        <table class="tbl">
          <thead><tr><th>电源</th><th>开关行为</th><th>延迟(s)</th><th>接通丢失</th><th>断开丢失</th></tr></thead>
          <tbody>
            <tr v-for="s in ov.sources" :key="s.id">
              <td class="mono small">{{ s.code }}</td>
              <td>
                <select class="input sm-input" :value="s.sim_mode" @change="saveSim(s, { sim_mode: $event.target.value })">
                  <option value="auto_success">自动成功</option>
                  <option value="auto_reject">自动拒绝</option>
                  <option value="manual">人工触发</option>
                </select>
              </td>
              <td><input class="input sm-delay" type="number" min="0" max="60" step="0.2" :value="s.sim_delay_seconds" @change="saveSim(s, { sim_delay_seconds: Number($event.target.value) })" /></td>
              <td><input type="checkbox" :checked="s.sim_drop_connect" @change="saveSim(s, { sim_drop_connect: $event.target.checked })" /></td>
              <td><input type="checkbox" :checked="s.sim_drop_disconnect" @change="saveSim(s, { sim_drop_disconnect: $event.target.checked })" /></td>
            </tr>
          </tbody>
        </table>

        <div class="divider"></div>
        <h4 style="margin:0 0 6px">晚到 / 旧事务回执注入</h4>
        <div class="grid cols-2">
          <div class="field"><label>工单</label>
            <select class="input" v-model="inject.order_id">
              <option v-for="o in allOrders" :key="o.id" :value="o.id">{{ o.order_no }} · {{ o.branch_code }} · {{ o.kind }}</option>
            </select>
          </div>
          <div class="field"><label>动作</label>
            <select class="input" v-model="inject.action"><option value="connect">接线/送电</option><option value="disconnect">断开</option></select>
          </div>
        </div>
        <div class="row">
          <input class="input" style="max-width:220px" v-model="inject.receipt_no" placeholder="回执号（留空自动生成）" />
          <button class="btn amber" @click="injectReceipt">提交旧事务回执</button>
        </div>
      </div>

      <div class="card">
        <div class="card-title"><h3>开关/接线回执流</h3><span class="small muted">applied / duplicate / stale / loss</span></div>
        <div style="max-height:460px;overflow:auto">
          <div v-for="r in ov.receipts" :key="r.id" class="receipt-row">
            <div class="row">
              <span class="tag" :class="dispTag(r.disposition)">{{ r.disposition }}</span>
              <span class="tag" :class="r.result==='confirmed' ? 'green' : r.result==='rejected' ? 'red' : 'amber'">{{ r.result }}</span>
              <span class="small">{{ r.action==='connect' ? '送电' : '断开' }} · 电源 #{{ r.source_id || '—' }}</span>
              <span class="spacer"></span>
              <button v-if="r.order_id" class="btn sm" @click="retransmit(r)">重传</button>
            </div>
            <div class="small mono muted" style="word-break:break-all">{{ r.receipt_no }} · {{ r.source_tag }}</div>
            <div v-if="r.note" class="small" :style="{ color: r.disposition==='loss' ? 'var(--red)' : 'var(--muted)' }">{{ r.note }}</div>
          </div>
          <div v-if="!ov.receipts.length" class="muted small">暂无回执。</div>
        </div>
      </div>
    </div>

    <!-- 切换弹窗 -->
    <div v-if="switchMode" class="modal-mask" @click.self="switchMode=null">
      <div class="modal">
        <h3>切换电源：{{ switchMode.code }}</h3>
        <p class="small muted">切换将先生成旧源断开工单与新的接线送电工单。必须先取得断开回执，才能确认新连接；任一回执未知时不会双接电源。</p>
        <div class="field"><label>目标电源</label>
          <select class="input" v-model.number="switchTarget">
            <option v-for="s in switchableSources" :key="s.id" :value="s.id">{{ s.code }} · {{ s.status_label }} · 额定 {{ s.rated_kw }}kW</option>
          </select>
        </div>
        <div class="row" style="justify-content:flex-end">
          <button class="btn" @click="switchMode=null">取消</button>
          <button class="btn primary" @click="doSwitch">生成切换工单</button>
        </div>
      </div>
    </div>
  </div>
  <div v-else class="card">加载供电态势中…</div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import api from '../api.js'
import { toast } from '../toast.js'
import { powerStore, refreshPower } from '../store.js'

const ov = computed(() => powerStore.overview)
const switchMode = ref(null)
const switchTarget = ref(null)
const inject = reactive({ order_id: null, action: 'connect', receipt_no: '' })
const newPlan = reactive({ permit_id: null, strategy: 'independent' })
let timer = null

async function load() {
  try {
    const data = await refreshPower()
    if (!inject.order_id) {
      const o = data.plans.flatMap((p) => p.orders)[0]
      if (o) inject.order_id = o.id
    }
  } catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}
onMounted(async () => { await load(); timer = setInterval(load, 3000) })

const ex = computed(() => ov.value?.example || { independent: {}, centralized: {} })
const inService = computed(() => (ov.value?.sources || []).filter((s) => s.status === 'running').length)
const connectedBranches = computed(() => (ov.value?.branches || []).filter((b) => b.connected).length)
const activeFaults = computed(() => (ov.value?.faults || []).filter((x) => x.status === 'active').length)
const heldPermits = computed(() => (ov.value?.permit_power || []).filter((p) => p.power_hold).length)
const allOrders = computed(() => (ov.value?.plans || []).flatMap((p) => p.orders))
const creatablePermits = computed(() => {
  const withPlan = new Set((ov.value?.plans || []).map((p) => p.permit_id))
  return (ov.value?.permit_power || []).filter(
    (pp) => !withPlan.has(pp.permit_id) && ['approved', 'active'].includes(pp.status || '')
  )
})
const switchableSources = computed(() =>
  (ov.value?.sources || []).filter((s) => !['offline', 'making_safe'].includes(s.status) && s.id !== switchMode.value?.source_id)
)

function barPct(s) { return Math.min(100, Math.round((s.load_kw / Math.max(1, s.rated_kw)) * 100)) + '%' }
function srcTag(st) { return { running: 'green', available: 'blue', offline: 'red', making_safe: 'amber' }[st] || '' }
function planTag(st) { return { active: 'green', approved: 'blue', proposed: 'amber', applied: 'amber', suspended: 'red', completed: 'purple' }[st] || '' }
function taskTag(st) { return { running: 'green', starting: 'amber', queued: 'blue', planned: '', stopped: 'red', cancelled: 'red', standby: 'purple' }[st] || '' }
function branchTag(st) { return { connected: 'green', isolated: 'blue', planned: '', fault: 'red', offline: 'red' }[st] || '' }
function dispTag(d) { return { applied: 'green', duplicate: 'amber', stale: 'red', loss: 'red' }[d] || '' }
function simLabel(m) { return { auto_success: '自动成功', auto_reject: '自动拒绝', manual: '人工触发' }[m] || m }
function faultKind(k) { return { branch_fault: '支路故障', source_fault: '电源故障' }[k] || k }
function pendingSwitchLabel(s) {
  return { pending_disconnect: '待旧源断开', pending_connect: '待新连接确认', disconnect_unknown: '断开回执未知' }[s] || s
}
function pendingOrders(p) { return p.orders.filter((o) => o.status === 'pending') }

async function post(url, body = {}, okMsg) {
  try {
    const { data } = await api.post(url, body)
    if (okMsg) toast(typeof okMsg === 'function' ? okMsg(data) : okMsg, 'success', 6000)
    await load()
    return data
  } catch (e) {
    const d = e.response?.data?.detail
    toast(d?.message || d || e.message, 'error', 8000)
    await load()
    throw e
  }
}

function applyPlan(p) { post(`/api/power/plans/${p.id}/apply`, { note: '夜间作业临时供电申请' }, '临时供电申请已提交') }
async function createPlan() {
  try {
    const { data } = await api.post('/api/power/plans', {
      permit_id: newPlan.permit_id, strategy: newPlan.strategy,
    })
    toast(`已生成方案 ${data.code}，可提交临时供电申请`, 'success')
    await load()
  } catch (e) { toast(e.response?.data?.detail?.message || e.response?.data?.detail || e.message, 'error', 7000) }
}function approvePlan(p) { post(`/api/power/plans/${p.id}/approve`, { note: '配电连接审批通过' }, '配电连接已审批，已生成电工接线/送电工单') }
function deenergize(p) { if (confirm('下发整方案断电工单？')) post(`/api/power/plans/${p.id}/deenergize`, { reason: '调度断电处置' }, '已下发断电工单') }
function confirmOrder(o) { post(`/api/power/orders/${o.id}/confirm`, {}, '电工已确认，支路状态已更新') }
function rejectOrder(o) { post(`/api/power/orders/${o.id}/reject`, { note: '现场条件不满足' }, '工单已退回') }
function startTask(t) { post(`/api/power/tasks/${t.id}/startup`, {}, (d) => d.message || `启动许可：峰值 ${d.peak_kw}kW / 额定 ${d.rated_kw}kW`) }
function cancelStartup(t) { post(`/api/power/tasks/${t.id}/cancel-startup`, { reason: '现场取消启动' }, '启动已取消，峰值占用已释放') }
function stopTask(t) { post(`/api/power/tasks/${t.id}/stop`, { reason: '停机处置' }, '已停机') }
function resumeTask(t) { post(`/api/power/tasks/${t.id}/resume`, {}, (d) => d.message || '已恢复') }
function disconnectBranch(b) { if (confirm(`断开支路 ${b.code}？`)) post(`/api/power/branches/${b.id}/disconnect`, { reason: '断电处置' }, '已下发断电工单') }
function faultBranch(b) { post(`/api/power/branches/${b.id}/fault`, { note: '模拟器注入支路故障' }, '已登记支路故障，相关任务停工') }
function clearFault(f) { post(`/api/power/faults/${f.id}/clear`, {}, '故障已排除，支路隔离，须重新接线送电') }
function resolveUnknown(b, off) { post(`/api/power/branches/${b.id}/resolve-unknown`, { old_source_confirmed_off: off }, (d) => d.message) }
function confirmPowerReady(pp) { post(`/api/power/permits/${pp.permit_id}/confirm-power-ready`, {}, '供电已重新确认，主任务恢复开工依据') }

function openSwitch(b) { switchMode.value = b; switchTarget.value = switchableSources.value[0]?.id || null }
function doSwitch() {
  if (!switchTarget.value) return toast('请选择目标电源', 'error')
  post(`/api/power/branches/${switchMode.value.id}/switch`, { new_source_id: switchTarget.value }, '已生成断开与新连接工单')
  switchMode.value = null
}

async function saveSim(s, body) {
  try { await api.put(`/api/power/sources/${s.id}/config`, body); toast('开关模拟配置已保存'); load() }
  catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}
async function injectReceipt() {
  if (!inject.order_id) return toast('请选择工单', 'error')
  try {
    const { data } = await api.post('/api/power/receipts', {
      order_id: inject.order_id, action: inject.action, result: 'confirmed',
      receipt_no: inject.receipt_no || null, note: '人工注入：旧事务回执晚到',
    })
    toast(`回执处置：${data.disposition}${data.message ? ' · ' + data.message : ''}`, data.disposition === 'stale' ? 'error' : 'info', 7000)
    load()
  } catch (e) { toast(e.response?.data?.detail?.message || e.message, 'error') }
}
async function retransmit(r) {
  try { const { data } = await api.post(`/api/power/receipts/${r.id}/retransmit`); toast(`重传处置：${data.disposition}`, 'info'); load() }
  catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}
</script>

<style scoped>
.src-card { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; margin-bottom: 10px; }
.bar { height: 8px; background: #e2e8f0; border-radius: 999px; overflow: hidden; margin-top: 6px; }
.bar-fill { height: 100%; border-radius: 999px; transition: width .3s; }
.order-row { display: flex; align-items: center; gap: 8px; padding: 8px 0; border-bottom: 1px dashed var(--line); flex-wrap: wrap; }
.receipt-row { padding: 8px 0; border-bottom: 1px dashed var(--line); }
.sm-input { width: 108px; padding: 4px 8px; font-size: 12px; }
.sm-delay { width: 64px; padding: 4px 8px; font-size: 12px; }
</style>
