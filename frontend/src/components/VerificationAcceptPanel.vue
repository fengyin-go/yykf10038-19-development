<template>
  <section class="accept-panel" data-testid="verification-accept-panel">
    <header class="accept-head">
      <div>
        <h3>外站核验包核对验收</h3>
        <p>恢复组办理「确认验收」前，先核对外站核验包内该地块的<b>实际签认面积</b>；未完整签认的面积不得验收，验收结果自动回填栖息地评估接续办理记录。</p>
      </div>
      <RouterLink class="btn" to="/verification" data-testid="open-verification-workbench">打开外站核验包工作台 →</RouterLink>
    </header>

    <div v-if="loading" class="muted">正在加载核验包与恢复记录…</div>
    <div v-else-if="loadError" class="error-text">{{ loadError }}</div>

    <template v-else>
      <div class="link-rows">
        <article v-for="row in linkedRows" :key="row.id" class="link-card" :data-testid="`accept-card-${row.id}`">
          <div class="link-main">
            <div class="link-title">
              <span class="plot-tag">{{ plotName(String(row.verification_plot_code)) }}</span>
              {{ row['恢复区域'] }}
            </div>
            <div class="link-meta">
              申报恢复面积：<b>{{ row['恢复面积'] }}</b>
              ｜恢复状态：{{ row.status }}
              <template v-if="plotState(row)">
                ｜核验包签认状态：
                <span :class="['state-badge', plotState(row)?.fully_signed ? 'ok' : 'warn']">
                  {{ plotState(row)?.sign_state }}
                </span>
                ｜可验签认面积：<b>{{ plotState(row)?.verifiable_area_mu ?? 0 }} 亩</b>
                <template v-if="plotState(row)?.boundary_changed_after_export">
                  <span class="dispute-badge">边界已更正：仅认出件旧范围 {{ plotState(row)?.scope_area_mu }} 亩</span>
                </template>
              </template>
              <template v-else>｜<span class="muted">暂无包含该地块的核验包</span></template>
            </div>
            <div v-if="results[row.id]" :class="['accept-result', results[row.id]?.ok ? 'ok' : 'bad']"
                 :data-testid="`accept-result-${row.id}`">
              {{ results[row.id]?.message }}
            </div>
          </div>
          <button
            class="btn primary"
            type="button"
            :data-testid="`verify-accept-btn-${row.id}`"
            :disabled="busyId === row.id"
            @click="accept(row)"
          >
            {{ busyId === row.id ? '核对中…' : '核对签认面积并办理验收' }}
          </button>
        </article>
        <p v-if="!linkedRows.length" class="muted">当前恢复记录未关联外站核验地块。</p>
      </div>

      <details class="habitat-log" open>
        <summary>栖息地评估 #4 接续办理记录（验收回填留痕，{{ logs.length }} 条）</summary>
        <ol class="log-list" data-testid="habitat-continuation-logs">
          <li v-for="log in [...logs].reverse()" :key="log['记录编号']" :data-testid="`habitat-log-${log['记录编号']}`">
            <div class="log-head">
              <span class="log-stage">{{ log['环节'] }}</span>
              <span class="log-time">{{ log['时间'] }}</span>
            </div>
            <div class="log-content">{{ log['办理内容'] }}</div>
          </li>
          <li v-if="!logs.length" class="muted">暂无接续记录；导出核验包或办理验收后在此留痕。</li>
        </ol>
      </details>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  acceptRestoration,
  listContinuationRecords,
  listPackages,
  getPackage,
  type HabitatLogRecord,
  type PackageSummary,
  type PlotReconciliation,
} from '@/api/verification'
import type { EntryRow } from '@/data/types'

const emit = defineEmits<{ (e: 'changed'): void }>()

const loading = ref(true)
const loadError = ref('')
const restorationRows = ref<EntryRow[]>([])
const packages = ref<PackageSummary[]>([])
const latestDetail = ref<Awaited<ReturnType<typeof getPackage>> | null>(null)
const logs = ref<HabitatLogRecord[]>([])
const busyId = ref<number | null>(null)
const results = ref<Record<number, { ok: boolean; message: string }>>({})

const PLOT_NAMES: Record<string, string> = { JIA: '甲点', YI: '乙点' }
function plotName(code: string): string {
  return PLOT_NAMES[code] ?? code
}

const linkedRows = computed(() =>
  restorationRows.value.filter((row) => Boolean(row.verification_plot_code)),
)

function plotState(row: EntryRow): PlotReconciliation | undefined {
  const code = String(row.verification_plot_code)
  return latestDetail.value?.reconciliation.plots.find((p) => p.plot_code === code)
}

async function reload() {
  loading.value = true
  loadError.value = ''
  try {
    const [page, pkgResp, logResp] = await Promise.all([
      listEntries('restoration', {}),
      listPackages(),
      listContinuationRecords(4),
    ])
    restorationRows.value = page.items
    packages.value = pkgResp.packages
    logs.value = logResp.records
    const latest = pkgResp.packages.reduce<PackageSummary | null>(
      (acc, item) => (acc === null || item.package_id > acc.package_id ? item : acc),
      null,
    )
    latestDetail.value = latest ? await getPackage(latest.package_id) : null
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '核验数据加载失败'
  } finally {
    loading.value = false
  }
}

async function accept(row: EntryRow) {
  const id = Number(row.id)
  busyId.value = id
  results.value[id] = { ok: true, message: '正在核对外站核验包实际签认面积…' }
  try {
    const result = await acceptRestoration({
      restoration_id: id,
      operator: '植被恢复组（列表页办理）',
    })
    results.value[id] = { ok: true, message: result.message }
    emit('changed')
    await reload()
  } catch (error) {
    results.value[id] = {
      ok: false,
      message: error instanceof Error ? error.message : '验收办理失败',
    }
  } finally {
    busyId.value = null
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.accept-panel {
  background: #fff;
  border: 1px solid var(--border, #d8dee6);
  border-radius: 10px;
  padding: 14px 16px;
  margin: 12px 0;
}
.accept-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }
.accept-head h3 { margin: 0 0 4px; font-size: 15px; }
.accept-head p { margin: 0; font-size: 12.5px; color: var(--muted, #64748b); line-height: 1.7; max-width: 760px; }
.link-rows { display: flex; flex-direction: column; gap: 10px; margin: 12px 0; }
.link-card { display: flex; justify-content: space-between; gap: 12px; align-items: center; border: 1px solid #e6eaf0; border-radius: 8px; padding: 10px 12px; background: #fbfcfe; }
.link-title { font-size: 14px; font-weight: 600; margin-bottom: 4px; }
.plot-tag { display: inline-block; background: #eaf2ff; color: #1f6feb; border-radius: 4px; padding: 1px 7px; font-size: 12px; margin-right: 8px; }
.link-meta { font-size: 12.5px; color: #475569; line-height: 1.8; }
.state-badge { border-radius: 4px; padding: 1px 7px; font-size: 12px; }
.state-badge.ok { background: #e7f6ec; color: #15803d; }
.state-badge.warn { background: #fff4e5; color: #b45309; }
.dispute-badge { display: inline-block; margin-left: 8px; background: #fdecec; color: #b42318; border-radius: 4px; padding: 1px 7px; font-size: 12px; }
.accept-result { margin-top: 6px; font-size: 12.5px; line-height: 1.6; padding: 6px 9px; border-radius: 6px; }
.accept-result.ok { background: #e7f6ec; color: #15803d; }
.accept-result.bad { background: #fdecec; color: #b42318; }
.habitat-log { border-top: 1px dashed var(--border, #d8dee6); padding-top: 8px; }
.habitat-log summary { cursor: pointer; font-size: 13px; font-weight: 600; }
.log-list { list-style: none; margin: 8px 0 0; padding: 0; max-height: 260px; overflow-y: auto; }
.log-list li { border-left: 3px solid #1f6feb; background: #f8fafc; border-radius: 0 6px 6px 0; padding: 7px 10px; margin-bottom: 6px; }
.log-head { display: flex; justify-content: space-between; font-size: 12px; }
.log-stage { font-weight: 700; color: #1f6feb; }
.log-time { color: #94a3b8; }
.log-content { font-size: 12.5px; color: #334155; line-height: 1.7; margin-top: 2px; }
.muted { color: var(--muted, #64748b); font-size: 12.5px; }
</style>
