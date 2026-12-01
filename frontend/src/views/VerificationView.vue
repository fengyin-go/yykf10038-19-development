<template>
  <section class="page verification-page" data-testid="verification-page">
    <header class="page-head">
      <div>
        <h2>外站核验包</h2>
        <p class="page-desc">
          从栖息地评估导出携带地块清单的外站核验文件，冻结出件边界；指定外站人员现场签回、断线重试幂等去重、雨停原包接续补测；
          植被恢复组按实际签认面积办理地块验收并回填栖息地接续记录。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="vp-scenario-run" :disabled="runningScenario" @click="runScenario">
          {{ runningScenario ? '场景演练中…' : '一键演练甲10亩/乙20亩脚本' }}
        </button>
        <button class="btn primary" type="button" data-testid="vp-export-open" @click="openExport">
          导出外站核验包文件
        </button>
      </div>
    </header>

    <div v-if="banner" :class="['vp-banner', banner.kind]" data-testid="vp-banner">{{ banner.text }}</div>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">核验包数量</span><strong class="stat-value">{{ packages.length }}</strong></article>
      <article class="stat-card">
        <span class="stat-label">完整签认地块</span>
        <strong class="stat-value">{{ totalCompletePlots }} / {{ totalPlots }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">实际签认可验面积</span>
        <strong class="stat-value">{{ totalSignedArea }} 亩</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">恢复验收记录</span>
        <strong class="stat-value">{{ totalAcceptances }}</strong>
      </article>
    </div>

    <!-- 标准场景演练结果 -->
    <section v-if="scenarioSteps" class="card scenario-card" data-testid="vp-scenario-log">
      <h3>标准场景脚本执行结果（{{ scenarioSteps.filter((s) => s.ok).length }}/{{ scenarioSteps.length }} 通过）</h3>
      <ol class="scenario-steps">
        <li v-for="step in scenarioSteps" :key="step.step" :class="step.ok ? 'pass' : 'fail'">
          <span class="step-mark">{{ step.ok ? '✓' : '✗' }}</span>
          <span class="step-name">{{ step.step }}</span>
          <span class="step-detail">{{ step.detail }}</span>
        </li>
      </ol>
    </section>

    <div class="vp-layout">
      <!-- 左列：包列表 + 人员 + 边界台账 -->
      <div class="vp-side-col">
        <section class="card">
          <h3>核验包列表</h3>
          <table class="data-table compact">
            <thead><tr><th>包编号</th><th>状态</th><th>签认地块</th><th>可验面积</th></tr></thead>
            <tbody>
              <tr
                v-for="pkg in packages"
                :key="pkg.package_id"
                :data-testid="`vp-package-row-${pkg.package_id}`"
                :class="{ selected: selectedId === pkg.package_id }"
                @click="selectPackage(pkg.package_id)"
              >
                <td class="code-cell">{{ pkg.package_code }}</td>
                <td>{{ pkg.status }}</td>
                <td>{{ pkg.plots_complete }}/{{ pkg.plot_count }}</td>
                <td>{{ pkg.signed_verifiable_area_mu }} 亩</td>
              </tr>
              <tr v-if="!packages.length"><td colspan="4" class="empty-state">尚未导出核验包</td></tr>
            </tbody>
          </table>
        </section>

        <section class="card">
          <h3>本单位指定外站人员</h3>
          <table class="data-table compact">
            <thead><tr><th>人员</th><th>外站</th><th>指定</th></tr></thead>
            <tbody>
              <tr v-for="s in signers" :key="s.signer_id">
                <td>{{ s.name }}<div class="sub">{{ s.signer_id }}</div></td>
                <td>{{ s.station }}</td>
                <td><span :class="['state-badge', s.designated ? 'ok' : 'bad']">{{ s.designated ? '已指定' : '未授权' }}</span></td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="card">
          <h3>地块边界版本台账（改录不回写已出件包）</h3>
          <div v-for="plot in plotsRegistry" :key="plot.plot_code" class="boundary-block">
            <div class="boundary-title">{{ plot.display_name }}</div>
            <ul class="version-list">
              <li v-for="v in plot.boundary_versions" :key="v.boundary_version_id" :class="{ current: v.is_current }">
                <code>{{ v.boundary_version_id }}</code> · {{ v.area_mu }} 亩 · {{ v.version_label }}
                <span v-if="v.is_current" class="state-badge ok">当前</span>
              </li>
            </ul>
            <form class="correction-form" @submit.prevent="addCorrection(plot.plot_code)">
              <input v-model="correctionArea[plot.plot_code]" :placeholder="`更正后面积(亩)，如 ${plot.boundary_versions.at(-1)?.area_mu}`" />
              <button class="btn" type="submit" :disabled="busy === plot.plot_code">登记边界更正</button>
            </form>
          </div>
        </section>
      </div>

      <!-- 右列：包详情与签回操作 -->
      <div class="vp-main-col">
        <section v-if="!detail" class="card empty-detail">
          <p>选择左侧核验包查看出件边界快照、签收回执与对账；或点击「导出外站核验包文件」创建新包。</p>
        </section>

        <template v-else>
          <section class="card" data-testid="vp-detail">
            <div class="detail-head">
              <div>
                <h3>{{ detail.package.package_code }}
                  <span :class="['state-badge', detail.reconciliation.all_plots_complete ? 'ok' : 'warn']">{{ detail.package.status }}</span>
                </h3>
                <div class="sub">来源：{{ detail.package.habitat_ref }} ｜ 出件时间 {{ detail.package.exported_at }} ｜ 出件人 {{ detail.package.exported_by }}</div>
                <div class="sub">清单哈希 <code>{{ detail.package.manifest_sha256.slice(0, 24) }}…</code></div>
              </div>
              <div class="detail-actions">
                <button class="btn" type="button" data-testid="vp-download" @click="downloadFile">下载核验包文件</button>
                <select v-model="conclusionSigner" data-testid="vp-conclusion-signer">
                  <option v-for="s in designatedSigners" :key="s.signer_id" :value="s.signer_id">{{ s.name }}（{{ s.station }}）</option>
                </select>
                <button class="btn primary" type="button" data-testid="vp-conclusion-btn" :disabled="busy === 'conclusion'" @click="issueConclusion">
                  出具整包结论
                </button>
              </div>
            </div>

            <div v-if="detail.reconciliation.latest_conclusion" class="conclusion-box" data-testid="vp-latest-conclusion">
              <b>最新整包结论 {{ detail.reconciliation.latest_conclusion.conclusion_id }}（{{ detail.reconciliation.latest_conclusion.issued_by }} 出具）：</b>
              {{ detail.reconciliation.latest_conclusion.verdict }}
            </div>

            <!-- 地块对账卡片 -->
            <article v-for="plot in detail.reconciliation.plots" :key="plot.plot_code" class="plot-card"
                     :data-testid="`vp-plot-${plot.plot_code}`" :data-state="plot.sign_state">
              <header class="plot-head">
                <div>
                  <h4>{{ plot.display_name }}
                    <span :class="['state-badge', plot.fully_signed ? 'ok' : 'warn']">{{ plot.sign_state }}</span>
                  </h4>
                  <div class="sub">
                    出件边界 <code>{{ plot.pinned_boundary_version }}</code>（{{ plot.scope_area_mu }} 亩）
                    ｜哈希 <code>{{ plot.pinned_boundary_hash.slice(7, 19) }}…</code>
                  </div>
                  <div v-if="plot.boundary_changed_after_export" class="dispute-line">
                    ⚠ 该地块边界已改录为 <code>{{ plot.current_boundary_version }}</code>（{{ plot.current_area_mu }} 亩）；
                    本包仍只认 {{ plot.pinned_boundary_version }} 出件范围，改录范围不能冒充原包范围。
                  </div>
                </div>
                <div class="plot-nums">
                  <div><span>实际可验签认</span><strong>{{ plot.verifiable_area_mu }} 亩</strong></div>
                  <div><span>部分实测证据</span><strong>{{ plot.partial_measured_area_mu }} 亩</strong></div>
                </div>
              </header>

              <!-- 签回表单 -->
              <div class="sign-form" :data-testid="`vp-sign-form-${plot.plot_code}`">
                <label>签认人
                  <select v-model="form(plot.plot_code).signerId" :data-testid="`vp-signer-${plot.plot_code}`">
                    <option v-for="s in signers" :key="s.signer_id" :value="s.signer_id">
                      {{ s.name }}（{{ s.station }}{{ s.designated ? '·指定' : '·未授权' }}）
                    </option>
                  </select>
                </label>
                <label>实测面积(亩)
                  <input v-model="form(plot.plot_code).area" inputmode="decimal" :data-testid="`vp-area-${plot.plot_code}`" />
                </label>
                <label>完成情况
                  <select v-model="form(plot.plot_code).completion" :data-testid="`vp-completion-${plot.plot_code}`">
                    <option value="complete">整块完整签认</option>
                    <option value="partial">部分实测（待补测）</option>
                  </select>
                </label>
                <label class="boundary-pick">
                  依据边界
                  <select
                    :value="boundaryChoice[plot.plot_code] ?? 'pinned'"
                    :data-testid="`vp-boundary-${plot.plot_code}`"
                    @change="onBoundaryChoice(plot.plot_code, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="pinned">出件快照 {{ plot.pinned_boundary_version }}（{{ plot.scope_area_mu }}亩）</option>
                    <option value="other">改录/其他版本（模拟范围错配）</option>
                  </select>
                </label>
                <label v-if="form(plot.plot_code).useOtherBoundary" class="boundary-other">
                  其他边界版本
                  <select v-model="form(plot.plot_code).otherVersionId">
                    <option v-for="v in otherVersions(plot.plot_code, plot.pinned_boundary_version)" :key="v.boundary_version_id" :value="v.boundary_version_id">
                      {{ v.boundary_version_id }}（{{ v.area_mu }}亩）
                    </option>
                  </select>
                </label>
                <label>幂等键(断线重试保持不变)
                  <input v-model="form(plot.plot_code).submissionId" :data-testid="`vp-key-${plot.plot_code}`" />
                </label>
                <label class="note-field">备注
                  <input v-model="form(plot.plot_code).note" placeholder="现场情况、天气、补测说明" />
                </label>
                <div class="form-actions">
                  <button class="btn primary" type="button"
                          :data-testid="`vp-submit-sign-${plot.plot_code}`"
                          :disabled="actionBusy === `${plot.plot_code}-sign`"
                          @click="submitSignback(plot.plot_code)">
                    提交现场签回
                  </button>
                  <button class="btn" type="button"
                          :data-testid="`vp-continue-${plot.plot_code}`"
                          :disabled="actionBusy === `${plot.plot_code}-continue`"
                          @click="continueAfterRain(plot.plot_code)">
                    雨停接续补测（原包）
                  </button>
                  <button class="btn ghost" type="button"
                          :data-testid="`vp-retry-${plot.plot_code}`"
                          :disabled="actionBusy === `${plot.plot_code}-retry`"
                          @click="retryLast(plot.plot_code)">
                    断线重试上一次
                  </button>
                </div>
              </div>

              <!-- 回执 -->
              <table v-if="plot.receipts.length" class="data-table compact receipt-table"
                     :data-testid="`vp-receipts-${plot.plot_code}`">
                <thead><tr><th>回执号</th><th>类型</th><th>签认人</th><th>边界版本</th><th>实测</th><th>完成</th><th>时间</th></tr></thead>
                <tbody>
                  <tr v-for="r in plot.receipts" :key="r.receipt_id">
                    <td>{{ r.receipt_id }}</td>
                    <td>{{ r.kind_label }}</td>
                    <td>{{ r.signer_name }}<div class="sub">{{ r.station }}</div></td>
                    <td><code>{{ r.boundary_version_id }}</code></td>
                    <td>{{ r.measured_area_mu }} 亩</td>
                    <td>{{ r.completion_label }}</td>
                    <td>{{ r.imported_at }}</td>
                  </tr>
                </tbody>
              </table>

              <!-- 被拒尝试 -->
              <div v-if="plot.rejected_attempts.length" class="rejected-box" :data-testid="`vp-rejected-${plot.plot_code}`">
                <div v-for="(a, i) in plot.rejected_attempts" :key="i" class="rejected-item">
                  ✗ 已拒导入：{{ a.signer_name }} 尝试以 <code>{{ a.attempted_boundary_version }}</code> 签回，
                  应为出件边界 <code>{{ a.expected_boundary_version }}</code>；{{ a.reason }}
                </div>
              </div>
            </article>

            <details class="import-log">
              <summary>包内导入/流转日志（{{ detail.package.import_log.length }} 条）</summary>
              <ul>
                <li v-for="(log, i) in [...detail.package.import_log].reverse()" :key="i">
                  <span class="log-time">{{ log.at }}</span> — {{ log.message }}
                </li>
              </ul>
            </details>
          </section>

          <!-- 恢复验收回填 -->
          <section class="card acceptance-card" data-testid="vp-acceptance-card">
            <h3>植被恢复组 · 核对实际签认面积办理确认验收</h3>
            <p class="sub">验收按地块独立办理：无范围争议且已完整签认的地块可先行验收，不必等待整包回包齐备；结果回填栖息地评估接续办理记录。</p>
            <form class="accept-form" @submit.prevent="submitAcceptance">
              <label>恢复记录
                <select v-model.number="acceptRestorationId" data-testid="vp-accept-restoration">
                  <option v-for="row in restorationRows" :key="row.id" :value="Number(row.id)">
                    #{{ row.id }} {{ row['恢复区域'] }}（申报 {{ row['恢复面积'] }}，状态 {{ row.status }}）
                  </option>
                </select>
              </label>
              <label>验收经办人
                <input v-model="acceptOperator" data-testid="vp-accept-operator" />
              </label>
              <button class="btn primary" type="submit" data-testid="vp-accept-submit" :disabled="accepting">
                {{ accepting ? '核对验收中…' : '核对核验包签认面积并验收' }}
              </button>
            </form>
            <div v-if="acceptResult" :class="['vp-banner', acceptResult.ok ? 'ok' : 'bad']" data-testid="vp-accept-result">
              {{ acceptResult.message }}
            </div>
            <h4>栖息地评估 #4 接续办理记录</h4>
            <ol class="habitat-log-list" data-testid="vp-habitat-logs">
              <li v-for="log in [...habitatLogs].reverse()" :key="log['记录编号']">
                <div><b>{{ log['环节'] }}</b> <span class="log-time">{{ log['时间'] }}</span></div>
                <div>{{ log['办理内容'] }}</div>
              </li>
              <li v-if="!habitatLogs.length" class="muted">暂无记录。</li>
            </ol>
          </section>
        </template>
      </div>
    </div>

    <!-- 导出弹窗 -->
    <div v-if="showExport" class="modal-backdrop" data-testid="vp-export-modal">
      <form class="modal" @submit.prevent="confirmExport">
        <h3>导出外站核验包文件</h3>
        <label class="create-field">
          <span>来源栖息地评估记录 ID</span>
          <input v-model.number="exportHabitatId" type="number" min="1" data-testid="vp-export-habitat-id" />
        </label>
        <div class="create-field">
          <span>携带的评估地块清单（导出时冻结边界快照）</span>
          <label v-for="plot in plotsRegistry.filter((p) => p.habitat_id === exportHabitatId)" :key="plot.plot_code" class="check-line">
            <input type="checkbox" :value="plot.plot_code" v-model="exportPlotCodes" :data-testid="`vp-export-plot-${plot.plot_code}`" />
            {{ plot.display_name }}（当前 {{ plot.boundary_versions.at(-1)?.area_mu }} 亩，{{ plot.boundary_versions.at(-1)?.boundary_version_id }}）
          </label>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="showExport = false">取消</button>
          <button class="btn primary" type="submit" data-testid="vp-export-confirm" :disabled="exporting || !exportPlotCodes.length">
            {{ exporting ? '导出中…' : '生成并导出核验包' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  acceptRestoration,
  continuePlot,
  correctBoundary,
  downloadPackageFile,
  exportPackage,
  getPackage,
  issueConclusion as issueConclusionApi,
  listContinuationRecords,
  listPackages,
  listPlots,
  listSigners,
  runScenarioOnServer,
  submitSignback as submitSignbackApi,
  type HabitatLogRecord,
  type PackageDetail,
  type PackageSummary,
  type PlotRegistryItem,
  type ScenarioStep,
  type Signer,
  type SignbackPayload,
} from '@/api/verification'
import type { EntryRow } from '@/data/types'

interface PlotFormState {
  signerId: string
  area: string
  completion: 'complete' | 'partial'
  useOtherBoundary: boolean
  otherVersionId: string
  submissionId: string
  note: string
}

const signers = ref<Signer[]>([])
const plotsRegistry = ref<PlotRegistryItem[]>([])
const packages = ref<PackageSummary[]>([])
const selectedId = ref<number | null>(null)
const detail = ref<PackageDetail | null>(null)
const banner = ref<{ kind: 'ok' | 'bad'; text: string } | null>(null)
const busy = ref<string | null>(null)
const actionBusy = ref<string | null>(null)
const scenarioSteps = ref<ScenarioStep[] | null>(null)
const runningScenario = ref(false)
const habitatLogs = ref<HabitatLogRecord[]>([])
const restorationRows = ref<EntryRow[]>([])
const correctionArea = reactive<Record<string, string>>({ JIA: '10', YI: '18.6' })

const showExport = ref(false)
const exportHabitatId = ref(4)
const exportPlotCodes = ref<string[]>(['JIA', 'YI'])
const exporting = ref(false)
const conclusionSigner = ref('EXT-DD-03')

const acceptRestorationId = ref(4)
const acceptOperator = ref('植被恢复组孙建平')
const accepting = ref(false)
const acceptResult = ref<{ ok: boolean; message: string } | null>(null)

const plotForms = reactive<Record<string, PlotFormState>>({})
const boundaryChoice = reactive<Record<string, 'pinned' | 'other'>>({})
const lastCalls = reactive<Record<string, { kind: 'signback' | 'continue'; payload: SignbackPayload }>>({})

const designatedSigners = computed(() => signers.value.filter((s) => s.designated))
const totalPlots = computed(() => packages.value.reduce((sum, p) => sum + p.plot_count, 0))
const totalCompletePlots = computed(() => packages.value.reduce((sum, p) => sum + p.plots_complete, 0))
const totalSignedArea = computed(() =>
  packages.value.reduce((sum, p) => sum + Number(p.signed_verifiable_area_mu || 0), 0).toFixed(1),
)
const totalAcceptances = computed(() => packages.value.reduce((sum, p) => sum + p.acceptance_count, 0))

function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

function form(code: string): PlotFormState {
  if (!plotForms[code]) {
    plotForms[code] = {
      signerId: code === 'YI' ? 'EXT-QS-02' : 'EXT-YD-01',
      area: '0',
      completion: 'complete',
      useOtherBoundary: false,
      otherVersionId: '',
      submissionId: `web-${code.toLowerCase()}-${Math.random().toString(36).slice(2, 8)}`,
      note: '',
    }
  }
  return plotForms[code]
}

// 边界下拉选择与表单布尔状态同步
function onBoundaryChoice(code: string, value: string) {
  const choice = value === 'other' ? 'other' : 'pinned'
  boundaryChoice[code] = choice
  form(code).useOtherBoundary = choice === 'other'
  if (choice === 'other' && !form(code).otherVersionId) {
    const plot = plotsRegistry.value.find((p) => p.plot_code === code)
    const pinned = detail.value?.reconciliation.plots.find((p) => p.plot_code === code)?.pinned_boundary_version
    const others = (plot?.boundary_versions ?? []).filter((v) => v.boundary_version_id !== pinned)
    form(code).otherVersionId = others.at(-1)?.boundary_version_id ?? ''
  }
}

function otherVersions(code: string, pinnedId: string) {
  const plot = plotsRegistry.value.find((p) => p.plot_code === code)
  return (plot?.boundary_versions ?? []).filter((v) => v.boundary_version_id !== pinnedId)
}

function buildPayload(code: string): SignbackPayload {
  const f = form(code)
  return {
    signer_id: f.signerId,
    plot_code: code,
    measured_area_mu: f.area === '' ? 0 : Number(f.area),
    completion: f.completion,
    boundary_version_id: f.useOtherBoundary ? f.otherVersionId || undefined : undefined,
    submission_id: f.submissionId || undefined,
    note: f.note || undefined,
  }
}

async function loadPackages(selectLatest = false) {
  const resp = await listPackages()
  packages.value = resp.packages
  if (selectLatest && packages.value.length) {
    const latest = packages.value.reduce((a, b) => (b.package_id > a.package_id ? b : a))
    await selectPackage(latest.package_id)
  }
}

async function loadLogs() {
  const resp = await listContinuationRecords(4)
  habitatLogs.value = resp.records
}

async function selectPackage(id: number) {
  selectedId.value = id
  try {
    const data = await getPackage(id)
    detail.value = data
    for (const p of data.reconciliation.plots) {
      const f = form(p.plot_code)
      f.area = String(p.scope_area_mu)
      if (!f.otherVersionId) {
        const others = otherVersions(p.plot_code, p.pinned_boundary_version)
        f.otherVersionId = others.at(-1)?.boundary_version_id ?? p.current_boundary_version
      }
      boundaryChoice[p.plot_code] = 'pinned'
      f.useOtherBoundary = false
    }
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '核验包详情加载失败') }
  }
}

async function refreshAfterMutation() {
  await Promise.all([loadPackages(false), loadLogs()])
  if (selectedId.value != null) await selectPackage(selectedId.value)
}

async function submitSignback(code: string) {
  if (!detail.value) return
  const pid = detail.value.package.package_id
  const payload = buildPayload(code)
  lastCalls[code] = { kind: 'signback', payload }
  actionBusy.value = `${code}-sign`
  try {
    const res = await submitSignbackApi(pid, payload)
    banner.value = { kind: 'ok', text: `${res.message}（回执 ${res.receipt.receipt_id}）` }
    await refreshAfterMutation()
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '签回提交失败') }
  } finally {
    actionBusy.value = null
  }
}

async function continueAfterRain(code: string) {
  if (!detail.value) return
  const pid = detail.value.package.package_id
  const payload = buildPayload(code)
  lastCalls[code] = { kind: 'continue', payload }
  actionBusy.value = `${code}-continue`
  try {
    const { plot_code: _plotCode, ...continuePayload } = payload
    const res = await continuePlot(pid, code, continuePayload)
    banner.value = { kind: 'ok', text: `${res.message}（回执 ${res.receipt.receipt_id}）` }
    await refreshAfterMutation()
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '接续补测失败') }
  } finally {
    actionBusy.value = null
  }
}

async function retryLast(code: string) {
  const last = lastCalls[code]
  if (!detail.value) return
  if (!last) {
    banner.value = { kind: 'bad', text: '该地块还没有提交过签认，无法断线重试' }
    return
  }
  const pid = detail.value.package.package_id
  actionBusy.value = `${code}-retry`
  try {
    if (last.kind === 'signback') {
      const res = await submitSignbackApi(pid, last.payload)
      banner.value = { kind: 'ok', text: `断线重试完成：${res.message}` }
    } else {
      const { plot_code: _plotCode, ...continuePayload } = last.payload
      const res = await continuePlot(pid, code, continuePayload)
      banner.value = { kind: 'ok', text: `断线重试完成：${res.message}` }
    }
    await refreshAfterMutation()
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '重试失败') }
  } finally {
    actionBusy.value = null
  }
}

async function downloadFile() {
  if (!detail.value) return
  try {
    await downloadPackageFile(detail.value.package.package_id, detail.value.package.package_code)
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '文件下载失败') }
  }
}

async function issueConclusion() {
  if (!detail.value) return
  busy.value = 'conclusion'
  try {
    const res = await issueConclusionApi(detail.value.package.package_id, { signer_id: conclusionSigner.value })
    banner.value = { kind: 'ok', text: res.message }
    await refreshAfterMutation()
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '结论出具失败') }
  } finally {
    busy.value = null
  }
}

function openExport() {
  exportHabitatId.value = 4
  exportPlotCodes.value = plotsRegistry.value
    .filter((p) => p.habitat_id === 4)
    .map((p) => p.plot_code)
  showExport.value = true
}

async function confirmExport() {
  exporting.value = true
  try {
    const res = await exportPackage({ habitat_id: exportHabitatId.value, plot_codes: exportPlotCodes.value })
    showExport.value = false
    banner.value = {
      kind: 'ok',
      text: `已导出 ${res.package.package_code}：${res.message}；边界快照已冻结，可下载文件发往外站`,
    }
    await loadPackages(false)
    await selectPackage(res.package.package_id)
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '核验包导出失败') }
  } finally {
    exporting.value = false
  }
}

async function addCorrection(code: string) {
  const area = correctionArea[code]
  if (!area) {
    banner.value = { kind: 'bad', text: '请填写更正后面积' }
    return
  }
  busy.value = code
  try {
    const res = await correctBoundary(code, { area_mu: Number(area), note: '页面登记的边界勘界更正' })
    banner.value = { kind: 'ok', text: res.message + '；已出件核验包快照不受影响' }
    const plotsResp = await listPlots()
    plotsRegistry.value = plotsResp.plots
    if (selectedId.value != null) await selectPackage(selectedId.value)
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '边界更正登记失败') }
  } finally {
    busy.value = null
  }
}

async function submitAcceptance() {
  accepting.value = true
  acceptResult.value = null
  try {
    const res = await acceptRestoration({
      restoration_id: acceptRestorationId.value,
      operator: acceptOperator.value || '植被恢复组',
    })
    acceptResult.value = { ok: true, message: res.message }
    banner.value = { kind: 'ok', text: res.message }
    await refreshAfterMutation()
    const page = await listEntries('restoration', {})
    restorationRows.value = page.items
  } catch (error) {
    acceptResult.value = { ok: false, message: messageOf(error, '验收办理失败') }
    banner.value = { kind: 'bad', text: messageOf(error, '验收办理失败') }
  } finally {
    accepting.value = false
  }
}

async function runScenario() {
  runningScenario.value = true
  scenarioSteps.value = null
  try {
    const result = await runScenarioOnServer()
    scenarioSteps.value = result.steps
    banner.value = {
      kind: result.all_passed ? 'ok' : 'bad',
      text: result.all_passed
        ? `标准场景全部步骤通过（${result.package_code}），可在下方查看包详情与回填记录`
        : '标准场景存在失败步骤，请查看演练日志',
    }
    await Promise.all([loadPackages(false), loadLogs()])
    const latest = packages.value.reduce<PackageSummary | null>(
      (acc, item) => (acc === null || item.package_id > acc.package_id ? item : acc),
      null,
    )
    if (latest) await selectPackage(latest.package_id)
    const page = await listEntries('restoration', {})
    restorationRows.value = page.items
    const plotsResp = await listPlots()
    plotsRegistry.value = plotsResp.plots
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '场景演练执行失败') }
  } finally {
    runningScenario.value = false
  }
}

onMounted(async () => {
  try {
    const [signerResp, plotsResp, pkgResp, logResp, restoPage] = await Promise.all([
      listSigners(),
      listPlots(),
      listPackages(),
      listContinuationRecords(4),
      listEntries('restoration', {}),
    ])
    signers.value = signerResp.signers
    plotsRegistry.value = plotsResp.plots
    packages.value = pkgResp.packages
    habitatLogs.value = logResp.records
    restorationRows.value = restoPage.items
    if (packages.value.length) {
      const latest = packages.value.reduce((a, b) => (b.package_id > a.package_id ? b : a))
      await selectPackage(latest.package_id)
    }
  } catch (error) {
    banner.value = { kind: 'bad', text: messageOf(error, '核验包工作台初始化失败') }
  }
})
</script>

<style scoped>
.verification-page { max-width: 1280px; }
.vp-banner { border-radius: 8px; padding: 9px 12px; font-size: 13px; margin: 10px 0; line-height: 1.6; }
.vp-banner.ok { background: #e7f6ec; color: #15803d; border: 1px solid #b7e4c7; }
.vp-banner.bad { background: #fdecec; color: #b42318; border: 1px solid #f5c2c0; }
.card { background: #fff; border: 1px solid var(--border, #d8dee6); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.card h3 { margin: 0 0 10px; font-size: 15px; }
.card h4 { margin: 14px 0 8px; font-size: 14px; }
.sub { color: var(--muted, #64748b); font-size: 12px; font-weight: 400; margin-top: 2px; }
.muted { color: var(--muted, #64748b); font-size: 12.5px; }
code { background: #f1f5f9; border-radius: 4px; padding: 1px 5px; font-size: 12px; }
.vp-layout { display: grid; grid-template-columns: 340px 1fr; gap: 14px; align-items: start; }
.vp-side-col, .vp-main-col { min-width: 0; }
.data-table.compact th, .data-table.compact td { padding: 6px 8px; font-size: 12.5px; }
.data-table tbody tr { cursor: pointer; }
.data-table tbody tr.selected { background: #eaf2ff; }
.code-cell { font-family: monospace; font-size: 12px; white-space: nowrap; }
.state-badge { display: inline-block; border-radius: 4px; padding: 1px 7px; font-size: 12px; margin-left: 6px; }
.state-badge.ok { background: #e7f6ec; color: #15803d; }
.state-badge.warn { background: #fff4e5; color: #b45309; }
.state-badge.bad { background: #fdecec; color: #b42318; }
.boundary-block { border-top: 1px dashed #e6eaf0; padding: 8px 0; }
.boundary-title { font-size: 13px; font-weight: 600; margin-bottom: 6px; }
.version-list { list-style: none; margin: 0 0 8px; padding: 0; }
.version-list li { font-size: 12px; color: #475569; line-height: 1.9; }
.version-list li.current { color: #15803d; font-weight: 600; }
.correction-form { display: flex; gap: 6px; }
.correction-form input { flex: 1; min-width: 0; border: 1px solid var(--border, #d8dee6); border-radius: 6px; padding: 5px 8px; font-size: 12.5px; }
.correction-form .btn { padding: 5px 10px; font-size: 12.5px; }
.empty-detail { color: var(--muted, #64748b); font-size: 13px; padding: 30px 16px; text-align: center; }
.detail-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.detail-head h3 { display: flex; align-items: center; gap: 4px; }
.detail-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.detail-actions select { padding: 6px 8px; border: 1px solid var(--border, #d8dee6); border-radius: 6px; font-size: 12.5px; }
.conclusion-box { margin: 10px 0; background: #f0f7ff; border: 1px solid #cfe3ff; border-radius: 8px; padding: 9px 12px; font-size: 12.5px; line-height: 1.7; color: #1e40af; }
.plot-card { border: 1px solid #e6eaf0; border-radius: 10px; padding: 12px; margin-bottom: 14px; background: #fbfcfe; }
.plot-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.plot-head h4 { margin: 0 0 4px; font-size: 14px; }
.dispute-line { margin-top: 6px; font-size: 12.5px; color: #b42318; line-height: 1.7; }
.plot-nums { display: flex; gap: 18px; }
.plot-nums div { text-align: right; }
.plot-nums span { display: block; font-size: 11.5px; color: var(--muted, #64748b); }
.plot-nums strong { font-size: 17px; }
.sign-form { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px 10px; margin: 12px 0; padding: 10px; background: #fff; border: 1px solid #e6eaf0; border-radius: 8px; }
.sign-form label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--muted, #64748b); }
.sign-form input, .sign-form select { border: 1px solid var(--border, #d8dee6); border-radius: 6px; padding: 6px 8px; font-size: 13px; width: 100%; }
.sign-form .note-field { grid-column: span 2; }
.form-actions { grid-column: 1 / -1; display: flex; gap: 8px; flex-wrap: wrap; }
.receipt-table { margin-top: 6px; }
.rejected-box { margin-top: 8px; background: #fdecec; border-radius: 8px; padding: 8px 10px; }
.rejected-item { font-size: 12.5px; color: #b42318; line-height: 1.7; }
.import-log { margin-top: 6px; font-size: 12.5px; }
.import-log summary { cursor: pointer; font-weight: 600; }
.import-log ul { margin: 8px 0 0; padding-left: 18px; max-height: 220px; overflow-y: auto; }
.import-log li { line-height: 1.8; color: #475569; }
.log-time { color: #94a3b8; font-size: 11.5px; margin-right: 4px; }
.accept-form { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; margin: 10px 0; }
.accept-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted, #64748b); min-width: 220px; flex: 1; }
.accept-form select, .accept-form input { border: 1px solid var(--border, #d8dee6); border-radius: 6px; padding: 7px 9px; font-size: 13px; }
.habitat-log-list { list-style: none; margin: 8px 0 0; padding: 0; max-height: 300px; overflow-y: auto; }
.habitat-log-list li { border-left: 3px solid #1f6feb; background: #f8fafc; border-radius: 0 6px 6px 0; padding: 7px 10px; margin-bottom: 6px; font-size: 12.5px; line-height: 1.7; color: #334155; }
.scenario-card { background: #0f172a; color: #e2e8f0; }
.scenario-card h3 { color: #fff; }
.scenario-steps { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); gap: 4px 16px; }
.scenario-steps li { display: flex; gap: 8px; align-items: baseline; font-size: 12.5px; line-height: 1.6; }
.step-mark { font-weight: 700; }
.scenario-steps li.pass .step-mark { color: #4ade80; }
.scenario-steps li.fail .step-mark { color: #f87171; }
.step-name { font-weight: 600; white-space: nowrap; }
.step-detail { color: #94a3b8; }
.check-line { display: flex; align-items: center; gap: 8px; font-size: 13px; margin: 6px 0; }
@media (max-width: 1100px) {
  .vp-layout { grid-template-columns: 1fr; }
  .sign-form { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
