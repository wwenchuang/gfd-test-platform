<script setup lang="ts">
import { exactCase } from '../utils/executionCaseSelection'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { X } from 'lucide-vue-next'

import type { ExecutionCaseResult, ExecutionView } from '../api/contracts'
import { executionMetrics, executionTypeLabel, hasLoadedCaseEvidence } from '../utils/executionPresentation'
import CaseResultList from './CaseResultList.vue'
import ReportSummary from './ReportSummary.vue'
import CaseEvidence from './CaseEvidence.vue'
import FailureAnalysisPanel from './FailureAnalysisPanel.vue'

const props = defineProps<{ execution: ExecutionView; initialCaseId?: string; loadingCaseKeys?: string[]; caseEvidenceErrors?: Record<string, string> }>()
const emit = defineEmits<{ close: []; edit: [result: ExecutionCaseResult, execution: ExecutionView]; rerunCase: [result: ExecutionCaseResult, execution: ExecutionView]; loadEvidence: [result: ExecutionCaseResult] }>()
const active = ref<ExecutionCaseResult | null>(exactCase(props.execution.case_results, props.initialCaseId))
const metrics = computed(() => executionMetrics(props.execution))
const drawer = ref<HTMLElement | null>(null)
const listPane = ref<HTMLElement | null>(null)
const evidencePane = ref<HTMLElement | null>(null)
let returnTarget: HTMLElement | null = null

onMounted(async () => {
  returnTarget = document.activeElement instanceof HTMLElement ? document.activeElement : null
  await nextTick()
  focusableElements()[0]?.focus()
  await revealActiveRow()
})
onBeforeUnmount(() => returnTarget?.focus())
watch([() => props.execution.id, () => props.initialCaseId], () => {
  active.value = exactCase(props.execution.case_results, props.initialCaseId)
})
watch(() => props.execution.case_results, results => {
  active.value = exactCase(results, active.value?.execution_case_id ?? props.initialCaseId)
})
watch(() => {
  const result = active.value
  return [
    result?.execution_case_id,
    result?.status,
    result?.evidence_loaded,
    Object.keys(result?.sanitized_result || {}).length,
  ]
}, async () => {
  if (active.value && !hasLoadedCaseEvidence(active.value)) emit('loadEvidence', active.value)
  await nextTick()
  if (evidencePane.value) evidencePane.value.scrollTop = 0
  await revealActiveRow()
}, { immediate: true })

async function revealActiveRow(): Promise<void> {
  await nextTick()
  const pane = listPane.value
  const selected = pane?.querySelector<HTMLElement>('.active')
  if (!pane || !selected) return
  const bounds = pane.getBoundingClientRect()
  const row = selected.getBoundingClientRect()
  if (row.height > pane.clientHeight || row.top < bounds.top) pane.scrollTop += row.top - bounds.top
  else if (row.bottom > bounds.bottom) pane.scrollTop += row.bottom - bounds.bottom
}

function evidenceKey(result: ExecutionCaseResult): string {
  return `${props.execution.id}:${result.execution_case_id}`
}

function focusableElements(): HTMLElement[] {
  if (!drawer.value) return []
  return Array.from(drawer.value.querySelectorAll<HTMLElement>(
    'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
  )).filter(element => !element.hasAttribute('hidden'))
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    emit('close')
    return
  }
  if (event.key !== 'Tab') return
  const focusable = focusableElements()
  if (!focusable.length) {
    event.preventDefault()
    drawer.value?.focus()
    return
  }
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}
</script>

<template>
  <aside ref="drawer" class="execution-detail-drawer" role="dialog" aria-modal="true" aria-label="执行详情" tabindex="-1" @keydown="handleKeydown">
    <header><div><h2>执行详情</h2><span>{{ executionTypeLabel(execution) }}</span></div><button class="mini-icon" type="button" title="关闭详情" @click="emit('close')"><X :size="17" /></button></header>
    <ReportSummary :summary="execution.summary" :elapsed-duration-ms="metrics.elapsedDurationMs" :case-duration-ms="metrics.caseDurationMs" :environment-name="execution.environment_name" />
    <details class="execution-detail-identifiers">
      <summary>用于 AI 实战的记录编号</summary>
      <p>选择编号后复制；切换用例时子用例编号会更新。</p>
      <p>执行编号：<code data-testid="practice-execution-id">{{ execution.id }}</code></p>
      <p v-if="active">子用例编号：<code data-testid="practice-case-id">{{ active.execution_case_id }}</code></p>
    </details>
    <div class="execution-detail-grid">
      <div ref="listPane" class="execution-detail-list" role="region" aria-label="用例结果列表" tabindex="0">
        <CaseResultList :results="execution.case_results" :active-id="active?.execution_case_id" @select="active = $event" />
      </div>
      <div ref="evidencePane" class="execution-detail-evidence" role="region" aria-label="当前用例证据" tabindex="0">
        <CaseEvidence v-if="active" :result="active" :loading="loadingCaseKeys?.includes(evidenceKey(active))" :error="caseEvidenceErrors?.[evidenceKey(active)]" @retry="emit('loadEvidence', $event)" @edit="emit('edit', $event, execution)" @rerun="emit('rerunCase', $event, execution)">
          <template #investigation><FailureAnalysisPanel :run-id="execution.id" /></template>
        </CaseEvidence>
        <p v-else-if="initialCaseId !== undefined" class="state-message" role="status">当前执行中未找到指定用例，请核对编号。</p>
        <FailureAnalysisPanel v-else :run-id="execution.id" />
      </div>
    </div>
  </aside>
</template>
