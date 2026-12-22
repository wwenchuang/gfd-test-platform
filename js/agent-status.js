// agent-status.js
// Extracted from task-manager.html (no logic changes).

let agentHistoryRequestSeq = 0;
let agentRunSelectionSeq = 0;
let taskAppBusinessLineDraft = [];

function agentStatusText(status) {
  const map = {
    START: '未开始',
    pending: '未开始',
    running: '执行中',
    RUNNING: '执行中',
    success: '成功',
    SUCCESS: '成功',
    failed: '失败',
    PARTIAL_FAILED: '部分失败',
    skipped: '跳过',
    SKIPPED: '跳过',
    waiting: '等待人工确认',
    WAIT_CONFIRM: '等待人工确认',
    WAIT_CONFIRM_RUN: '等待人工确认',
    WAIT_CONFIRM_BUG: '等待人工确认',
    FAILED: '失败',
    CANCELLED: '已取消',
    DONE: '成功',
    FINISH: '成功'
  };
  return map[status] || status || '未开始';
}

function agentRunStatus(run) {
  return String(run?.status || '').toUpperCase();
}

function agentRunIsTerminal(run) {
  return ['DONE', 'FINISH', 'FAILED', 'CANCELLED'].includes(agentRunStatus(run));
}

function agentRunStepFieldLabel(run) {
  return agentRunIsTerminal(run) ? '结束步骤' : '当前步骤';
}

function agentFailureDisplayText(value, fallback = '暂无') {
  if (value == null || value === '') return fallback;
  if (typeof value === 'string' || typeof value === 'number') {
    return String(value).replace(/\s+/g, ' ').trim().slice(0, 200) || fallback;
  }
  if (Array.isArray(value)) {
    const text = value.slice(0, 3)
      .map(item => agentFailureDisplayText(item, ''))
      .filter(Boolean)
      .join('；');
    return text.slice(0, 200) || fallback;
  }
  if (typeof value === 'object') {
    const candidates = [
      value.conclusion,
      value.rootCause,
      value.root_cause,
      value.failureReason,
      value.failure_reason,
      value.reason,
      value.message,
      value.summary,
      value.error,
    ];
    for (const candidate of candidates) {
      if (candidate == null || candidate === '' || candidate === value) continue;
      const text = agentFailureDisplayText(candidate, '');
      if (text) return text;
    }
    return '已记录结构化失败信息，请查看下方诊断';
  }
  return fallback;
}

function agentRunPanelTitle(run) {
  const status = agentRunStatus(run);
  if (agentRunHasBlockingFailureWithoutResult(run)) return '最近失败';
  if (status === 'DONE' || status === 'FINISH') return '最近完成';
  if (status === 'FAILED') return '最近失败';
  if (status === 'CANCELLED') return '已取消任务';
  if (/WAIT_CONFIRM/.test(status)) return '等待你确认';
  return '当前运行';
}

function parseAgentTime(value) {
  const text = String(value || '').trim();
  if (!text) return NaN;
  return Date.parse(text.replace(' ', 'T'));
}

function agentRunElapsedText(run) {
  if (!run?.createdAt) return '-';
  const start = parseAgentTime(run.createdAt);
  if (!Number.isFinite(start)) return '-';
  const status = agentRunStatus(run);
  const endCandidate = agentRunIsTerminal(run)
    ? (run.finishedAt || run.endedAt || run.updatedAt)
    : null;
  const end = endCandidate ? parseAgentTime(endCandidate) : Date.now();
  const seconds = Math.max(0, Math.round(((Number.isFinite(end) ? end : Date.now()) - start) / 1000));
  if (seconds >= 3600) {
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return `${h}h${m}m`;
  }
  if (seconds >= 60) return `${Math.floor(seconds / 60)}m${seconds % 60}s`;
  return `${seconds}s`;
}

function agentRunHasBlockingFailureWithoutResult(run) {
  const result = agentRunResultMeta(run || {});
  if (result.hasReportResult) return false;
  return (Array.isArray(run?.steps) ? run.steps : []).some(step => (
    ['FAILED', 'PARTIAL_FAILED'].includes(String(step?.status || '').toUpperCase())
  ));
}

function agentRunProgressColor(run) {
  const status = agentRunStatus(run);
  if (status === 'CANCELLED') return 'var(--danger)';
  const result = agentRunResultMeta(run);
  if (result.hasReportResult) {
    if (result.outcome === 'passed') return 'var(--success)';
    if (result.outcome === 'partial') return 'var(--warn)';
    if (result.outcome === 'failed') return 'var(--danger)';
  }
  if (agentRunHasBlockingFailureWithoutResult(run)) return 'var(--danger)';
  if (status === 'DONE' || status === 'FINISH') return 'var(--success)';
  if (status === 'FAILED' || status === 'CANCELLED') return 'var(--danger)';
  if (/WAIT_CONFIRM/.test(status)) return 'var(--warn)';
  return 'var(--accent)';
}

function agentRunPillClass(run) {
  const status = agentRunStatus(run);
  if (status === 'CANCELLED') return 'warn';
  const result = agentRunResultMeta(run);
  if (result.hasReportResult) {
    if (result.outcome === 'passed') return 'success';
    if (result.outcome === 'partial') return 'partial';
    if (result.outcome === 'failed') return 'failed';
  }
  if (agentRunHasBlockingFailureWithoutResult(run)) return 'failed';
  if (status === 'DONE' || status === 'FINISH') return 'success';
  if (status === 'FAILED' || status === 'CANCELLED') return 'warn';
  if (/WAIT_CONFIRM/.test(status)) return 'waiting';
  return '';
}

function agentRunCardStatusClass(run) {
  const status = agentRunStatus(run);
  if (status === 'CANCELLED') return 'cancelled';
  const result = agentRunResultMeta(run);
  if (result.hasReportResult) {
    if (result.outcome === 'passed') return 'success';
    if (result.outcome === 'partial') return 'partial';
    if (result.outcome === 'failed') return 'failed';
  }
  if (agentRunHasBlockingFailureWithoutResult(run)) return 'failed';
  if (status === 'DONE' || status === 'FINISH') return 'success';
  if (status === 'FAILED') return 'failed';
  if (status === 'CANCELLED') return 'cancelled';
  if (/WAIT_CONFIRM/.test(status)) return 'waiting';
  if (status === 'RUNNING') return 'running';
  return 'pending';
}

function agentRunResultSource(run) {
  const artifacts = (run && run.artifacts) || {};
  const summary = artifacts.summary || {};
  const execution = summary.execution || {};
  if (run?.reportSummary && Object.keys(run.reportSummary).length) return run.reportSummary;
  if (summary && Object.keys(summary).length) {
    const generation = artifacts.generationPipeline || {};
    return {
      conclusion: summary.conclusion || execution.label || '',
      outcome: execution.outcome || '',
      label: execution.label || summary.conclusion || '',
      hasExecution: execution.hasExecution,
      finalAttempted: execution.logicalAttemptCount || execution.attemptedCount || 0,
      finalPassed: execution.logicalPassedCount || execution.passedCount || 0,
      finalFailed: execution.logicalFailedCount || execution.failedCount || 0,
      finalTimeout: execution.logicalTimeoutCount || execution.timeoutCount || 0,
      finalRunning: execution.logicalRunningCount || execution.runningCount || 0,
      rawAttempted: execution.attemptedCount || 0,
      rawPassed: execution.passedCount || 0,
      rawFailed: execution.failedCount || 0,
      rawTimeout: execution.timeoutCount || 0,
      rawRunning: execution.runningCount || 0,
      recovered: execution.recoveredCount || 0,
      repairAttempted: execution.rerunAttemptCount || 0,
      attempted: execution.logicalAttemptCount || execution.attemptedCount || 0,
      passed: execution.logicalPassedCount || execution.passedCount || 0,
      failed: execution.logicalFailedCount || execution.failedCount || 0,
      timeout: execution.logicalTimeoutCount || execution.timeoutCount || 0,
      running: execution.logicalRunningCount || execution.runningCount || 0,
      generatedCases: generation.caseCount || summary.generatedCases || execution.generatedCases || 0,
      automationCases: generation.automationCaseCount || summary.automationCases || execution.automationCases || 0,
      generatedYaml: generation.yamlFileCount || summary.generatedYaml || execution.generatedYaml || 0,
      totalPlanned: execution.totalPlanned || 0,
      smokePlanned: execution.smokePlanned || 0,
      nonSmokePlanned: execution.nonSmokePlanned || 0,
      smokeAllFailed: execution.smokeAllFailed,
      smokeAttempted: execution.smokeAttemptCount || 0,
      smokePassed: execution.smokePassedCount || 0,
      smokeFailed: execution.smokeFailedCount || 0,
      smokeTimeout: execution.smokeTimeoutCount || 0,
      smokeRunning: execution.smokeRunningCount || 0,
      nonSmokeAttempted: execution.nonSmokeAttemptCount || 0,
      nonSmokePassed: execution.nonSmokePassedCount || 0,
      nonSmokeFailed: execution.nonSmokeFailedCount || 0,
      nonSmokeTimeout: execution.nonSmokeTimeoutCount || 0,
      nonSmokeRunning: execution.nonSmokeRunningCount || 0,
      productFailed: summary.productFailedJobCount ?? execution.productFailedCount ?? 0,
      scriptFailed: summary.brokenJobCount ?? execution.brokenCount ?? 0,
      unknownFailed: summary.unknownFailedJobCount ?? execution.unknownFailedCount ?? 0,
      phases: execution.phases || [],
      reportStatus: (artifacts.report || {}).status || '',
      orchestrationLabel: (summary.orchestration || {}).label || '',
      runStatus: (summary.orchestration || {}).runStatus || run?.status || ''
    };
  }
  return {};
}

function agentRunResultMeta(run) {
  const result = agentRunResultSource(run);
  const hasFinalCounts = ['finalAttempted', 'finalPassed', 'finalFailed', 'finalTimeout', 'finalRunning'].some(key => result[key] !== undefined && result[key] !== null && result[key] !== '');
  const rawAttempted = Number((hasFinalCounts ? result.finalAttempted : result.attempted) || 0);
  const rawPassed = Number((hasFinalCounts ? result.finalPassed : result.passed) || 0);
  const rawFailed = Number((hasFinalCounts ? result.finalFailed : result.failed) || 0);
  const rawTimeout = Number((hasFinalCounts ? result.finalTimeout : result.timeout) || 0);
  const rawRunning = Number((hasFinalCounts ? result.finalRunning : result.running) || 0);
  const rawAttemptedBeforeRepair = Number(result.rawAttempted || 0);
  const rawFailedBeforeRepair = Number(result.rawFailed || 0);
  const recovered = Number(result.recovered || 0);
  const repairAttempted = Number(result.repairAttempted || 0);
  const generatedCases = Number(result.generatedCases || 0);
  const automationCases = Number(result.automationCases || 0);
  const generatedYaml = Number(result.generatedYaml || 0);
  const totalPlanned = Number(result.totalPlanned || 0);
  const smokePlanned = Number(result.smokePlanned || 0);
  const nonSmokePlanned = Number(result.nonSmokePlanned || 0);
  const smokeAttempted = Number(result.smokeAttempted || 0);
  const smokePassed = Number(result.smokePassed || 0);
  const smokeFailed = Number(result.smokeFailed || 0);
  const smokeTimeout = Number(result.smokeTimeout || 0);
  const smokeRunning = Number(result.smokeRunning || 0);
  const nonSmokeAttempted = Number(result.nonSmokeAttempted || 0);
  const nonSmokePassed = Number(result.nonSmokePassed || 0);
  const nonSmokeFailed = Number(result.nonSmokeFailed || 0);
  const nonSmokeTimeout = Number(result.nonSmokeTimeout || 0);
  const nonSmokeRunning = Number(result.nonSmokeRunning || 0);
  const productFailed = Number(result.productFailed || 0);
  const scriptFailed = Number(result.scriptFailed || 0);
  const unknownFailed = Number(result.unknownFailed || 0);
  const bucketAttempted = smokeAttempted + nonSmokeAttempted;
  const bucketPassed = smokePassed + nonSmokePassed;
  const bucketFailed = smokeFailed + nonSmokeFailed;
  const bucketTimeout = smokeTimeout + nonSmokeTimeout;
  const bucketRunning = smokeRunning + nonSmokeRunning;
  const attempted = bucketAttempted || rawAttempted || (rawPassed + rawFailed + rawTimeout + rawRunning);
  const passed = hasFinalCounts
    ? Math.min(Math.max(0, rawPassed), attempted || rawPassed)
    : (bucketAttempted ? Math.min(bucketPassed, attempted) : (attempted ? Math.min(rawPassed, attempted) : rawPassed));
  const failed = hasFinalCounts
    ? Math.min(Math.max(0, rawFailed), Math.max(0, attempted - passed))
    : (bucketAttempted ? Math.min(bucketFailed, Math.max(0, attempted - passed)) : (attempted ? Math.min(rawFailed, Math.max(0, attempted - passed)) : rawFailed));
  const timeout = hasFinalCounts
    ? Math.min(Math.max(0, rawTimeout), Math.max(0, attempted - passed - failed))
    : (bucketAttempted ? Math.min(bucketTimeout, Math.max(0, attempted - passed - failed)) : (attempted ? Math.min(rawTimeout, Math.max(0, attempted - passed - failed)) : rawTimeout));
  const running = hasFinalCounts
    ? Math.min(Math.max(0, rawRunning), Math.max(0, attempted - passed - failed - timeout))
    : (bucketAttempted ? Math.min(bucketRunning, Math.max(0, attempted - passed - failed - timeout)) : (attempted ? Math.min(rawRunning, Math.max(0, attempted - passed - failed - timeout)) : rawRunning));
  const rawOutcome = String(result.outcome || '').toLowerCase();
  const label = result.conclusion || result.label || '';
  const hasReportResult = Boolean(result.hasExecution || attempted || rawPassed || rawFailed || rawTimeout || rawRunning || label || rawOutcome);
  const total = attempted || (passed + failed + timeout + running);
  const score = total ? `通过 ${passed} 条 / 共 ${total} 条` : '';
  const details = [
    score,
    failed ? `${failed} 失败` : '',
    timeout ? `${timeout} 超时` : '',
    running ? `${running} 执行中` : ''
  ].filter(Boolean).join(' · ');
  const outcome = rawOutcome || (failed || timeout ? (passed ? 'partial' : 'failed') : (passed ? 'passed' : ''));
  const projectedRunStatus = (
    (outcome === 'passed' || outcome === 'partial')
    && !result.smokeAllFailed
    && String(result.runStatus || run?.status || '').toUpperCase() === 'FAILED'
  ) ? 'DONE' : (result.runStatus || run?.status || '');
  return {
    hasReportResult,
    outcome,
    label: label || (hasReportResult ? '执行结果' : agentStatusText(run?.status)),
    total,
    passed,
    failed,
    timeout,
    running,
    generatedCases,
    automationCases,
    generatedYaml,
    totalPlanned,
    smokePlanned,
    nonSmokePlanned,
    smokeAttempted,
    smokePassed,
    smokeFailed,
    smokeTimeout,
    smokeRunning,
    nonSmokeAttempted,
    nonSmokePassed,
    nonSmokeFailed,
    nonSmokeTimeout,
    nonSmokeRunning,
    productFailed,
    scriptFailed,
    unknownFailed,
    phases: Array.isArray(result.phases) ? result.phases : [],
    rawAttempted: rawAttemptedBeforeRepair,
    rawFailed: rawFailedBeforeRepair,
    recovered,
    repairAttempted,
    score,
    details,
    smokeAllFailed: Boolean(result.smokeAllFailed),
    orchestrationLabel: result.orchestrationLabel || '',
    runStatus: projectedRunStatus
  };
}

function agentRunPhaseTotals(phases, matcher) {
  const totals = { attempted: 0, passed: 0, failed: 0, timeout: 0, running: 0, cancelled: 0, unknown: 0 };
  (Array.isArray(phases) ? phases : []).forEach(phase => {
    const name = String(phase?.phase || '').toLowerCase();
    if (!matcher(name, phase)) return;
    const passed = Number(phase.passed || 0);
    const failed = Number(phase.failed || 0);
    const timeout = Number(phase.timeout || 0);
    const running = Number(phase.running || 0);
    const cancelled = Number(phase.cancelled || 0);
    const unknown = Number(phase.unknown || 0);
    totals.passed += passed;
    totals.failed += failed;
    totals.timeout += timeout;
    totals.running += running;
    totals.cancelled += cancelled;
    totals.unknown += unknown;
    totals.attempted += passed + failed + timeout + running + cancelled + unknown;
  });
  return totals;
}

function agentRunExecutionBuckets(result) {
  const smoke = {
    attempted: result.smokeAttempted,
    passed: result.smokePassed,
    failed: result.smokeFailed,
    timeout: result.smokeTimeout,
    running: 0,
    cancelled: 0,
    unknown: 0
  };
  const explicitRemaining = Number(result.nonSmokeAttempted || 0) > 0;
  if (!smoke.attempted) {
    Object.assign(smoke, agentRunPhaseTotals(result.phases, name => name.includes('smoke') || name.includes('冒烟') || name.includes('首批')));
  }
  smoke.attempted = Math.min(Math.max(0, smoke.attempted), result.total || smoke.attempted);
  smoke.passed = Math.min(Math.max(0, smoke.passed), smoke.attempted);
  smoke.failed = Math.min(Math.max(0, smoke.failed), Math.max(0, smoke.attempted - smoke.passed));
  smoke.timeout = Math.min(Math.max(0, smoke.timeout), Math.max(0, smoke.attempted - smoke.passed - smoke.failed));
  const remainingAttempted = explicitRemaining ? Math.max(0, result.nonSmokeAttempted) : Math.max(0, result.total - smoke.attempted);
  const remainingPassed = explicitRemaining
    ? Math.min(Math.max(0, result.nonSmokePassed), remainingAttempted)
    : Math.min(Math.max(0, result.passed - smoke.passed), remainingAttempted);
  const remainingFailed = explicitRemaining
    ? Math.min(Math.max(0, result.nonSmokeFailed), Math.max(0, remainingAttempted - remainingPassed))
    : Math.min(Math.max(0, result.failed - smoke.failed), Math.max(0, remainingAttempted - remainingPassed));
  const remainingTimeout = explicitRemaining
    ? Math.min(Math.max(0, result.nonSmokeTimeout), Math.max(0, remainingAttempted - remainingPassed - remainingFailed))
    : Math.min(Math.max(0, result.timeout - smoke.timeout), Math.max(0, remainingAttempted - remainingPassed - remainingFailed));
  const remaining = {
    attempted: remainingAttempted,
    passed: remainingPassed,
    failed: remainingFailed,
    timeout: remainingTimeout,
    running: explicitRemaining
      ? Math.min(Math.max(0, result.nonSmokeRunning), Math.max(0, remainingAttempted - remainingPassed - remainingFailed - remainingTimeout))
      : Math.min(Math.max(0, result.running), Math.max(0, remainingAttempted - remainingPassed - remainingFailed - remainingTimeout)),
    cancelled: 0,
    unknown: 0
  };
  return {
    smoke: {...smoke, planned: Math.max(0, Number(result.smokePlanned || 0))},
    remaining: {...remaining, planned: Math.max(0, Number(result.nonSmokePlanned || 0))}
  };
}

function agentRunMetricHtml(label, value, detail = '') {
  return `
    <div class="agent-run-metric">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
      ${detail ? `<em>${escapeHtml(detail)}</em>` : ''}
    </div>
  `;
}

function agentRunFailureDetail(result, fallbackFailed = 0) {
  let remaining = Math.max(0, Number(fallbackFailed || 0));
  const productFailed = Math.min(Number(result.productFailed || 0), remaining);
  remaining -= productFailed;
  const scriptFailed = Math.min(Number(result.scriptFailed || 0), remaining);
  remaining -= scriptFailed;
  const unknownFailed = Math.min(Number(result.unknownFailed || 0), remaining);
  remaining -= unknownFailed;
  const unclassified = Math.max(0, remaining);
  return [
    productFailed ? `产品缺陷 ${productFailed}` : '',
    scriptFailed ? `脚本问题 ${scriptFailed}` : '',
    unknownFailed ? `未判定 ${unknownFailed}` : '',
    unclassified ? `失败 ${unclassified}` : ''
  ].filter(Boolean).join(' / ');
}

function agentRunResultSummaryHtml(run) {
  const result = agentRunResultMeta(run);
  if (!result.hasReportResult) return '';
  const buckets = agentRunExecutionBuckets(result);
  const totalText = result.total ? `${result.total} 条` : '-';
  const totalFailureDetail = agentRunFailureDetail(result, result.failed);
  const totalDetail = result.total
    ? [`通过 ${result.passed}`, totalFailureDetail || '失败 0', result.timeout ? `超时 ${result.timeout}` : ''].filter(Boolean).join(' / ')
    : '未执行';
  const smokeText = buckets.smoke.attempted ? `${buckets.smoke.attempted} 条` : '-';
  const smokeDetail = buckets.smoke.attempted
    ? [`通过 ${buckets.smoke.passed}`, buckets.smoke.failed ? `失败 ${buckets.smoke.failed}` : '失败 0', buckets.smoke.timeout ? `超时 ${buckets.smoke.timeout}` : ''].filter(Boolean).join(' / ')
    : '未执行';
  const remainingText = buckets.remaining.attempted
    ? `${buckets.remaining.attempted} 条`
    : (buckets.remaining.planned ? `0/${buckets.remaining.planned} 条` : '-');
  const remainingDetail = buckets.remaining.attempted
    ? [`通过 ${buckets.remaining.passed}`, buckets.remaining.failed ? `失败 ${buckets.remaining.failed}` : '失败 0', buckets.remaining.timeout ? `超时 ${buckets.remaining.timeout}` : '', buckets.remaining.running ? `执行中 ${buckets.remaining.running}` : ''].filter(Boolean).join(' / ')
    : (buckets.remaining.planned ? '已计划，未进入扩展执行' : '无非冒烟用例');
  const orchestration = [
    result.runStatus ? `Agent ${agentStatusText(result.runStatus)}` : '',
    result.recovered ? `修复恢复 ${result.recovered}` : '',
    result.rawFailed > result.failed ? `原始失败 ${result.rawFailed}` : '',
    result.smokeAllFailed ? '冒烟全失败' : ''
  ].filter(Boolean).join(' · ');
  return `
    <div class="agent-run-result">
      <div class="agent-run-result-head">
        <strong>${escapeHtml(result.details || result.label)}</strong>
        ${orchestration ? `<span>${escapeHtml(orchestration)}</span>` : ''}
      </div>
      <div class="agent-run-metrics">
        ${agentRunMetricHtml('总用例', totalText, totalDetail)}
        ${agentRunMetricHtml('冒烟', smokeText, smokeDetail)}
        ${agentRunMetricHtml('非冒烟', remainingText, remainingDetail)}
      </div>
    </div>
  `;
}

function agentRunCardMessage(run, lastStep, resultMeta) {
  const failedStep = (run?.steps || []).slice().reverse().find(step => ['FAILED', 'PARTIAL_FAILED'].includes(String(step.status || '').toUpperCase()));
  const failure = String(run?.status || '').toUpperCase() === 'FAILED' ? (run?.error || failedStep?.summary) : '';
  const text = String(failure || lastStep?.summary || run?.summary || run?.error || '').trim();
  if (!text) return '';
  if (resultMeta?.hasReportResult && /没有\s*PRODUCT_BUG|跳过缺陷草稿|不存在缺陷草稿/.test(text)) return '';
  if (resultMeta?.hasReportResult && text.length > 90) return '';
  return text;
}

function normalizeAgentRun(run) {
  if (!run) return null;
  const steps = Array.isArray(run.steps) ? run.steps : [];
  return {
    ...run,
    steps,
    artifacts: run.artifacts || {},
    confirmations: run.confirmations || [],
    options: run.options || {},
    status: run.status || 'START',
    currentStep: run.currentStep || 'START'
  };
}

function agentRunSortTime(run) {
  const created = parseAgentTime(run?.createdAt || run?.created_at || run?.startedAt || run?.started_at);
  if (Number.isFinite(created)) return created;
  const match = String(run?.runId || '').match(/(?:agent|gen|job)[-_](\d{10,})/);
  if (match) return Number(match[1]);
  const updated = parseAgentTime(run?.updatedAt || run?.updated_at || run?.finishedAt || run?.endedAt);
  return Number.isFinite(updated) ? updated : 0;
}

function agentRunsByCreatedDesc(runs, limit = 0) {
  const sorted = (runs || []).map(normalizeAgentRun).filter(Boolean).sort((a, b) => {
    const delta = agentRunSortTime(b) - agentRunSortTime(a);
    if (delta) return delta;
    return String(b.runId || '').localeCompare(String(a.runId || ''));
  });
  return limit > 0 ? sorted.slice(0, limit) : sorted;
}

function setAgentRuns(runs, limit = 0) {
  agentRuns = agentRunsByCreatedDesc(runs, limit);
  AppState.agentRuns = agentRuns;
  if (typeof updateNavigationBadges === 'function') updateNavigationBadges();
  return agentRuns;
}

function mergeAgentRun(run, limit = 50) {
  const normalized = normalizeAgentRun(run);
  if (!normalized?.runId) return null;
  const merged = [normalized, ...agentRuns.filter(item => item.runId !== normalized.runId)];
  setAgentRuns(merged, limit);
  return normalized;
}

function agentRunDisplayTime(run) {
  return String(run?.createdAt || run?.created_at || run?.startedAt || run?.updatedAt || '').replace('T', ' ').slice(0, 19);
}

function agentRunDisplayTimeCompact(run) {
  const full = agentRunDisplayTime(run);
  return full.length >= 16 ? full.slice(5, 16) : full;
}

function agentRunProgressPct(run) {
  if (!run) return 0;
  const explicit = Number(run.progress || 0);
  const status = agentRunStatus(run);
  if (status === 'DONE' || status === 'FINISH') return 100;

  const steps = Array.isArray(run.steps) ? run.steps : [];
  if (!steps.length) return Math.max(0, Math.min(100, Math.round(explicit || 0)));

  const doneStates = new Set(['SUCCESS', 'SKIPPED', 'PARTIAL_FAILED', 'FAILED', 'WAIT_CONFIRM']);
  let done = 0;
  let runningIndex = -1;
  steps.forEach((step, index) => {
    const state = String(step?.status || step?.state || '').toUpperCase();
    if (doneStates.has(state)) done += 1;
    if (state === 'RUNNING') runningIndex = index;
  });

  let derived = Math.round((done / Math.max(1, steps.length)) * 100);
  if (runningIndex >= 0) {
    derived = Math.max(derived, Math.round(((runningIndex + 0.35) / Math.max(1, steps.length)) * 100));
  }
  const merged = Math.max(explicit || 0, derived);
  if (status === 'FAILED' || status === 'CANCELLED') {
    return Math.max(1, Math.min(99, Math.round(merged || 1)));
  }
  return Math.max(0, Math.min(99, Math.round(merged)));
}

function currentAgentRun() {
  return normalizeAgentRun(agentCurrentRun || null);
}

function agentStepState(stepName, run = currentAgentRun()) {
  if (!run) return 'pending';
  const step = (run.steps || []).find(item => item.state === stepName || item.step === stepName);
  if (step?.success) return 'success';
  if (step && step.success === false) return 'failed';
  if (run.currentStep === stepName) {
    if (/WAIT_CONFIRM/.test(stepName) || /WAIT_CONFIRM/.test(run.status)) return 'waiting';
    return ['FAILED', 'CANCELLED', 'FINISH'].includes(run.status) ? run.status : 'running';
  }
  if ((run.confirmations || []).some(item => (
    stepName === 'WAIT_CONFIRM_RUN' && item.type === 'confirm_before_run'
  ) || (
    stepName === 'WAIT_CONFIRM_BUG' && /bug/i.test(item.type || '')
  ))) return 'waiting';
  return 'pending';
}

function agentProgressHtml(run = currentAgentRun()) {
  return `
    <div class="agent-steps">
      ${AGENT_STEPS.map(step => {
        const state = agentStepState(step, run);
        return `
          <div class="agent-step ${escapeHtml(state)}">
            <strong>${escapeHtml(agentStepLabel(step))}</strong>
            <span>${escapeHtml(agentStatusText(state))}</span>
          </div>
        `;
      }).join('')}
    </div>
  `;
}

function artifactHasValue(value) {
  if (value === undefined || value === null) return false;
  if (typeof value === 'string') return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === 'object') return Object.keys(value).length > 0;
  return true;
}

function firstArtifactValue(...values) {
  return values.find(artifactHasValue);
}

function agentGeneratedCaseArtifact(artifacts = {}) {
  const generatedCases = artifacts.generatedCases;
  const generatedGroups = artifacts.generatedCaseGroups || artifacts.yamlValidation?.executionGroups;
  const matchedCases = Array.isArray(artifacts.matchedCases) && artifacts.matchedCases.length
    ? artifacts.matchedCases
    : null;
  const payload = {};
  if (artifactHasValue(generatedCases)) payload.generatedCases = generatedCases;
  if (artifactHasValue(generatedGroups)) payload.executionGroups = generatedGroups;
  if (matchedCases) payload.matchedCases = matchedCases;
  if (artifactHasValue(artifacts.caseDraft)) payload.caseDraft = artifacts.caseDraft;
  if (artifactHasValue(artifacts.cases)) payload.cases = artifacts.cases;
  if (artifactHasValue(artifacts.qualityReport)) {
    const quality = artifacts.qualityReport || {};
    payload.qualitySummary = {
      status: quality.statusText || quality.status || '',
      totalCaseCount: quality.totalCaseCount,
      automationCaseCount: quality.automationCaseCount,
      manualCaseCount: quality.manualCaseCount,
      yamlFileCount: quality.yamlFileCount,
    };
  }
  return artifactHasValue(payload) ? payload : null;
}

function agentYamlRefsFromArtifacts(artifacts = {}) {
  const refs = [];
  const seen = new Set();
  const add = (raw, source, statusText = '') => {
    if (!raw || typeof raw !== 'object') return;
    const item = {...raw};
    item.source = item.source || source;
    item.statusText = item.statusText || statusText;
    const key = [
      item.module || '',
      item.file || item.name || '',
      item.path || '',
      item.source || '',
      item.statusText || '',
    ].join('::');
    if (seen.has(key)) return;
    seen.add(key);
    refs.push(item);
  };
  (Array.isArray(artifacts.yamlRefs) ? artifacts.yamlRefs : []).forEach(item => add(item, 'yamlRefs', '可执行'));
  (Array.isArray(artifacts.quarantinedYamlRefs) ? artifacts.quarantinedYamlRefs : []).forEach(item => add(item, 'quarantinedYamlRefs', '已隔离'));
  const validation = artifacts.yamlValidation || {};
  (Array.isArray(validation.quarantinedRefs) ? validation.quarantinedRefs : []).forEach(item => add(item, 'yamlValidation.quarantinedRefs', '已隔离'));
  const pipeline = artifacts.generationPipeline || {};
  (Array.isArray(pipeline.yamlFiles) ? pipeline.yamlFiles : []).forEach(file => {
    if (typeof file === 'string') add({file}, 'generationPipeline.yamlFiles', '已生成');
    else add(file, 'generationPipeline.yamlFiles', '已生成');
  });
  (Array.isArray(artifacts.generatedYamlPaths) ? artifacts.generatedYamlPaths : []).forEach(path => add({path}, 'generatedYamlPaths', '已生成'));
  return refs;
}

function agentYamlArtifactPayload(artifacts = {}) {
  const raw = firstArtifactValue(artifacts.generatedYaml, artifacts.yamlDraft, artifacts.yaml);
  if (typeof raw === 'string' && raw.trim()) return raw;
  const refs = agentYamlRefsFromArtifacts(artifacts);
  const validation = artifacts.yamlValidation || {};
  const pipeline = artifacts.generationPipeline || {};
  if (!refs.length && !artifactHasValue(validation) && !artifactHasValue(pipeline)) return null;
  return {
    note: refs.length
      ? '本次 YAML 已按单用例拆分保存，不再以内联大 YAML 展示。可在下方文件清单中打开或下载。'
      : '本次没有可展示的 Midscene YAML 文件。',
    yamlFiles: refs.map(item => ({
      module: item.module || '',
      file: item.file || item.name || '',
      path: item.path || '',
      status: item.statusText || item.executionLevel || item.level || item.reason || '',
      score: item.score || item.executableScore?.score || '',
      smoke: Boolean(item.smoke || item.smokeCandidate || item.runnerCandidate),
      issues: item.issues || item.executableScore?.errors || item.executableScore?.warnings || [],
    })),
    validation: artifactHasValue(validation) ? {
      ok: validation.ok,
      partialOk: validation.partialOk,
      passedCount: validation.passedCount,
      failedCount: validation.failedCount,
      issues: validation.issues || [],
    } : null,
    generation: artifactHasValue(pipeline) ? {
      caseSetId: pipeline.caseSetId,
      yamlFileCount: pipeline.yamlFileCount,
      caseCount: pipeline.caseCount,
      source: pipeline.source,
    } : null,
  };
}

function agentArtifactText(tab, run = currentAgentRun()) {
  if (!run) return '暂无 Agent 产物。启动 Agent 后这里会展示生成结果。';
  const artifacts = run.artifacts || {};
  if (!artifactHasValue(artifacts)) return 'Agent 运行详情尚未加载完整，请稍等或点击“查看轨迹”重新载入。';
  if (tab === 'plan') return stringifyArtifact(firstArtifactValue(artifacts.plan) || '暂无执行计划');
  if (tab === 'cases') return stringifyArtifact(agentGeneratedCaseArtifact(artifacts) || '暂无测试用例产物');
  if (tab === 'quality') return stringifyArtifact(artifacts.qualityReport || '暂无质量检查结果');
  if (tab === 'yaml') {
    const yamlPayload = agentYamlArtifactPayload(artifacts);
    return typeof yamlPayload === 'string'
      ? yamlPayload
      : stringifyArtifact(yamlPayload || '暂无 Midscene YAML');
  }
  if (tab === 'validation') return stringifyArtifact({
    yamlValidation: artifacts.yamlValidation || artifacts.validation || '暂无 YAML 校验结果',
    generatedCaseGroups: artifacts.generatedCaseGroups || artifacts.yamlValidation?.executionGroups || null,
    runnerExecutionGate: artifacts.runnerExecutionGate || null,
  });
  if (tab === 'logs') return stringifyArtifact(run.steps || []);
  if (tab === 'failure') return stringifyArtifact({
    analysis: artifacts.failureAnalysis || run.failureAnalysis || run.error || '暂无失败分析',
    failedExecutionItems: artifacts.failedExecutionItems || [],
    diagnosis: artifacts.diagnosis || null,
  });
  if (tab === 'repair') return stringifyArtifact({
    summary: artifacts.repairSummary || {},
    drafts: artifacts.repairDrafts || (artifacts.repairDraft ? [artifacts.repairDraft] : []),
  });
  if (tab === 'execution') return stringifyArtifact({
    jobProgress: artifacts.jobProgress || {},
    jobResult: artifacts.jobResult || {},
    rerunProgress: artifacts.rerunProgress || {},
    rerunResult: artifacts.rerunResult || {},
    rerunSources: artifacts.rerunSources || [],
  });
  if (tab === 'bug') return stringifyArtifact(artifacts.bugDraft || artifacts.bug || '暂无缺陷草稿');
  if (tab === 'summary') {
    const s = artifacts.summary || {};
    if (s && typeof s === 'object') {
      return [
        `结论：${s.conclusion || '-'}`,
        `目标：${s.target || run.target || '-'}`,
        `步骤：${s.completed || 0}/${s.totalSteps || 0} 成功，失败 ${s.failed || 0}，跳过 ${s.skipped || 0}`,
        `用例：${s.matchedCount || 0}，执行报告：${s.reportCount || 0}，失败任务：${s.failedJobCount || 0}`,
        `下一步：${(s.nextActions || []).join('；') || '暂无'}`,
      ].join('\n');
    }
    return stringifyArtifact(s || '暂无总结报告');
  }
  if (tab === 'report') {
    const r = artifacts.report || {};
    if (r && typeof r === 'object') {
      const counts = normalizedAgentReportCounts(r);
      const statusCount = (r.jobStatuses || []).length;
      return [
        `状态：${r.status || '-'}`,
        `执行报告：${counts.reportCount} 个`,
        `任务状态：${statusCount} 个`,
        `执行 YAML：${counts.yamlCount} 个`,
        `摘要：${r.summary || '-'}`,
      ].join('\n');
    }
    return stringifyArtifact(r || artifacts.sonicJob || '暂无最终报告');
  }
  return '';
}

function agentDiagnosisHtml(run = currentAgentRun()) {
  const diagnosis = run?.artifacts?.diagnosis || run?.diagnosis;
  if (!diagnosis || typeof diagnosis !== 'object') return '';
  const actions = Array.isArray(diagnosis.nextActions) ? diagnosis.nextActions : [];
  return `
    <div class="agent-diagnosis">
      ${diagnosis.rootCause ? `<div><strong>原因：</strong>${escapeHtml(diagnosis.rootCause)}</div>` : ''}
      ${diagnosis.impact ? `<div><strong>影响：</strong>${escapeHtml(diagnosis.impact)}</div>` : ''}
      ${actions.length ? `<div><strong>建议：</strong>${actions.map(item => `<span class="timeline-chip">${escapeHtml(item)}</span>`).join('')}</div>` : ''}
    </div>
  `;
}

function stringifyArtifact(value) {
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value ?? '', null, 2);
  } catch {
    return String(value ?? '');
  }
}

function agentReportIsHtml(item = {}) {
  const reportUrl = String(item.reportUrl || item.report_url || '').trim();
  const localPath = String(item.localPath || item.local_report_path || item.localReportPath || '').trim().toLowerCase();
  return Boolean(reportUrl) || localPath.endsWith('.html') || localPath.endsWith('.htm');
}

function agentReportLooksYaml(item = {}) {
  const file = String(item.file || item.name || item.path || '').trim().toLowerCase();
  const reportUrl = String(item.reportUrl || item.report_url || '').trim();
  return !reportUrl && (file.endsWith('.yaml') || file.endsWith('.yml'));
}

function normalizedAgentReportCounts(report = {}) {
  const rawReports = Array.isArray(report.executionReports)
    ? report.executionReports
    : (Array.isArray(report.reports) ? report.reports : []);
  const executionReports = rawReports.filter(item => agentReportIsHtml(item));
  const yamlFromReports = rawReports.filter(item => !agentReportIsHtml(item) && agentReportLooksYaml(item));
  const yamlRefs = Array.isArray(report.yamlExecutionRefs) ? report.yamlExecutionRefs : [];
  return {
    reportCount: executionReports.length,
    yamlCount: yamlRefs.length + yamlFromReports.length,
  };
}

function agentRiskHits(text) {
  const value = String(text || '');
  return AGENT_RISK_KEYWORDS.filter(keyword => value.includes(keyword));
}

function updateAgentRiskHint() {
  const input = document.getElementById('agent-goal');
  const hint = document.getElementById('agent-risk-hint');
  if (!input || !hint) return;
  const hits = agentRiskHits(input.value);
  hint.classList.toggle('show', hits.length > 0);
  hint.textContent = hits.length
    ? `命中风险关键词：${hits.join('、')}。Runner 测试机执行只提醒不阻断；平台级写操作仍需人工确认。`
    : '';
}

function agentRiskDetailFrom(run = {}, confirmation = {}) {
  const artifacts = run && run.artifacts ? run.artifacts : {};
  const detail = (confirmation && confirmation.riskDetail)
    || (run && run.riskDetail)
    || (artifacts && artifacts.riskReview)
    || {};
  const runRiskHits = Array.isArray(run.riskHits) ? run.riskHits.join('、') : String(run.riskHits || '');
  return {
    keyword: String((confirmation && confirmation.riskKeyword) || detail.keyword || runRiskHits || '').trim(),
    source: String((confirmation && confirmation.riskSource) || detail.source || '').trim(),
    snippet: String((confirmation && confirmation.riskSnippet) || detail.snippet || '').trim(),
  };
}

function agentRiskDetailHtml(detail = {}, options = {}) {
  const keyword = String(detail.keyword || '').trim();
  const source = String(detail.source || '').trim();
  const snippet = String(detail.snippet || '').trim();
  if (!keyword && !source && !snippet) return '';
  const cls = options.compact ? 'agent-risk-detail compact' : 'agent-risk-detail';
  return `
    <div class="${cls}">
      ${keyword ? `<div><strong>风险关键词</strong><span>${escapeHtml(keyword)}</span></div>` : ''}
      ${source ? `<div><strong>风险来源</strong><span>${escapeHtml(source)}</span></div>` : ''}
      ${snippet ? `<div><strong>触发片段</strong><span>${escapeHtml(snippet)}</span></div>` : ''}
    </div>
  `;
}

function agentInputFormatBytes(size) {
  if (typeof formatBytes === 'function') return formatBytes(size || 0);
  const num = Number(size || 0);
  if (!Number.isFinite(num) || num <= 0) return '0 B';
  if (num < 1024) return `${Math.round(num)} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / 1024 / 1024).toFixed(1)} MB`;
}

function agentSourceTypeText(type) {
  const key = String(type || '').toLowerCase();
  return {
    manual: '直接输入',
    requirement: '需求资料',
    figma: 'Figma 设计稿',
    failed_job: '失败任务'
  }[key] || key || '直接输入';
}

function agentInputFileKindText(kind) {
  const key = String(kind || '').toLowerCase();
  if (key === 'screenshot') return '截图';
  if (key === 'requirement_text') return '文本';
  if (key === 'requirement_file') return '文档';
  return kind || '资料';
}

function agentInputSummaryFromRun(run = {}) {
  const fromServer = run.inputSummary && typeof run.inputSummary === 'object' ? run.inputSummary : {};
  const artifacts = run.artifacts && typeof run.artifacts === 'object' ? run.artifacts : {};
  const source = artifacts.sourceContext && typeof artifacts.sourceContext === 'object' ? artifacts.sourceContext : {};
  const normalized = run.normalizedInput && typeof run.normalizedInput === 'object' ? run.normalizedInput : {};
  const sourceInputs = normalized.sourceInputs && typeof normalized.sourceInputs === 'object'
    ? normalized.sourceInputs
    : ((run.sourceInputs && typeof run.sourceInputs === 'object') ? run.sourceInputs : {});
  const refs = run.sourceRefs && typeof run.sourceRefs === 'object' ? run.sourceRefs : {};
  const files = Array.isArray(fromServer.files) ? fromServer.files : (Array.isArray(source.uploadedFiles) ? source.uploadedFiles : (Array.isArray(normalized.files) ? normalized.files : (Array.isArray(sourceInputs.files) ? sourceInputs.files : [])));
  const images = Array.isArray(fromServer.images) ? fromServer.images : (Array.isArray(source.uploadedImages) ? source.uploadedImages : (Array.isArray(normalized.images) ? normalized.images : (Array.isArray(sourceInputs.images) ? sourceInputs.images : [])));
  const figmaUsed = Array.isArray(fromServer.figmaUsedPages) ? fromServer.figmaUsedPages : (Array.isArray(source.figmaUsedPages) ? source.figmaUsedPages : (Array.isArray(source.uiDesigns) ? source.uiDesigns : []));
  const figmaIgnored = Array.isArray(fromServer.figmaIgnoredPages) ? fromServer.figmaIgnoredPages : (Array.isArray(source.figmaIgnoredPages) ? source.figmaIgnoredPages : []);
  const figmaUrl = String(fromServer.figmaUrl || source.figmaUrl || normalized.figmaUrl || sourceInputs.figmaUrl || refs.figmaUrl || refs.figma_url || '').trim();
  const sourceType = String(fromServer.sourceType || source.sourceType || run.sourceType || normalized.sourceType || 'manual').trim();
  const requirementFileCount = Number(fromServer.requirementFileCount ?? source.requirementFileCount ?? files.filter(file => String(file.kind || '').toLowerCase() !== 'screenshot').length);
  const screenshotCount = Number(fromServer.screenshotCount ?? source.imageCount ?? images.length);
  const figmaPageCount = Number(fromServer.figmaPageCount ?? figmaUsed.length);
  const figmaIgnoredCount = Number(fromServer.figmaIgnoredCount ?? figmaIgnored.length);
  const figmaUiImageCount = Number(fromServer.figmaUiImageCount ?? source.figmaImageCount ?? (Array.isArray(source.uiDesignAssets) ? source.uiDesignAssets.length : 0));
  const target = String(fromServer.target || run.target || run.options?.goal || run.goal || normalized.text || '').trim();
  const requirementTextPreview = String(
    fromServer.requirementTextPreview
    || source.requirementText
    || normalized.requirementText
    || sourceInputs.requirementText
    || run.requirementText
    || ''
  ).trim();
  const badges = Array.isArray(fromServer.badges) && fromServer.badges.length ? fromServer.badges : [
    `来源：${agentSourceTypeText(sourceType)}`,
    `Figma：${figmaUrl ? '1 个链接' : '未提供'}`,
    `Figma 页面：${figmaPageCount}`,
    `Figma UI 图：${figmaUiImageCount}`,
    `上传文档：${requirementFileCount}`,
    `上传截图：${screenshotCount}`
  ];
  return {
    target,
    sourceType,
    sourceTypeText: fromServer.sourceTypeText || agentSourceTypeText(sourceType),
    requirementTextPreview,
    figmaUrl,
    sourceSummary: fromServer.sourceSummary || source.sourceSummary || '',
    figmaPageCount,
    figmaIgnoredCount,
    figmaUiImageCount,
    requirementFileCount,
    screenshotCount,
    files,
    images,
    figmaUsedPages: figmaUsed,
    figmaIgnoredPages: figmaIgnored,
    appName: fromServer.appName || run.appName || '',
    appPackage: fromServer.appPackage || run.appPackage || run.app_package || '',
    platform: fromServer.platform || run.platform || '',
    scope: fromServer.scope || run.scope || '',
    mode: fromServer.mode || run.mode || '',
    executionMode: fromServer.executionMode || run.executionMode || '',
    runnerId: fromServer.runnerId || run.runnerId || normalized.runnerId || '',
    deviceId: fromServer.deviceId || run.deviceId || normalized.deviceId || '',
    deviceStrategy: fromServer.deviceStrategy || run.deviceStrategy || normalized.deviceStrategy || '',
    model: fromServer.model || run.aiModel || run.model || '',
    badges,
    compactLine: fromServer.compactLine || badges.slice(0, 6).join('；')
  };
}

function agentInputSummaryHtml(run = {}, options = {}) {
  const summary = agentInputSummaryFromRun(run);
  const compact = Boolean(options.compact);
  const badges = summary.badges.slice(0, compact ? 6 : 10);
  const files = Array.isArray(summary.files) ? summary.files : [];
  const figmaPages = Array.isArray(summary.figmaUsedPages) ? summary.figmaUsedPages : [];
  const hasDetails = summary.requirementTextPreview || summary.figmaUrl || files.length || figmaPages.length;
  if (compact) {
    if (options.collapsed) {
      const compactFacts = [
        summary.sourceTypeText || '',
        summary.figmaPageCount ? `Figma ${summary.figmaPageCount} 页` : '',
        summary.figmaUiImageCount ? `UI 图 ${summary.figmaUiImageCount}` : '',
        summary.requirementFileCount ? `文档 ${summary.requirementFileCount}` : '',
        summary.screenshotCount ? `截图 ${summary.screenshotCount}` : ''
      ].filter(Boolean).join(' · ');
      return `
        <details class="agent-input-summary compact collapsed">
          <summary>
            <span>本次输入</span>
            <em>${escapeHtml(compactFacts || '直接输入')}</em>
          </summary>
          <div class="agent-input-chips">${badges.map(item => `<span>${escapeHtml(item)}</span>`).join('')}</div>
          ${summary.requirementTextPreview ? `<div class="agent-input-line">${escapeHtml(summary.requirementTextPreview.slice(0, 180))}${summary.requirementTextPreview.length > 180 ? '...' : ''}</div>` : ''}
          <div class="agent-input-run-line">
            <span>运行编号：${escapeHtml(run.runId || '-')}</span>
            <span>设备：${escapeHtml(summary.deviceStrategy === 'auto' ? '自动选择' : [summary.runnerId, summary.deviceId].filter(Boolean).join(' / ') || '-')}</span>
            <span>模型：${escapeHtml(summary.model || '-')}</span>
          </div>
        </details>
      `;
    }
    return `
      <div class="agent-input-summary compact">
        <div class="agent-input-summary-title">本次输入</div>
        <div class="agent-input-chips">${badges.map(item => `<span>${escapeHtml(item)}</span>`).join('')}</div>
        ${summary.requirementTextPreview ? `<div class="agent-input-line">${escapeHtml(summary.requirementTextPreview.slice(0, 160))}${summary.requirementTextPreview.length > 160 ? '...' : ''}</div>` : ''}
      </div>
    `;
  }
  return `
    <div class="agent-side-card agent-input-summary">
      <div class="agent-side-title">本次输入资料</div>
      <div class="agent-input-chips">${badges.map(item => `<span>${escapeHtml(item)}</span>`).join('')}</div>
      <div class="agent-input-grid">
        <div><strong>测试目标</strong><span>${escapeHtml(summary.target || '未填写')}</span></div>
        <div><strong>应用/包名</strong><span>${escapeHtml([summary.appName, summary.appPackage].filter(Boolean).join(' / ') || '未指定')}</span></div>
        <div><strong>执行设备</strong><span>${escapeHtml(summary.deviceStrategy === 'auto' ? '自动选择在线设备' : [summary.runnerId, summary.deviceId].filter(Boolean).join(' / ') || '未指定')}</span></div>
        <div><strong>模型</strong><span>${escapeHtml(summary.model || '按模型策略自动选择')}</span></div>
      </div>
      ${summary.figmaUrl ? `<div class="agent-input-block"><strong>Figma / UI 链接</strong><p>${escapeHtml(summary.figmaUrl)}</p></div>` : ''}
      ${summary.requirementTextPreview ? `<div class="agent-input-block"><strong>需求/补充说明</strong><p>${escapeHtml(summary.requirementTextPreview)}</p></div>` : ''}
      ${summary.sourceSummary ? `<div class="agent-input-block"><strong>解析摘要</strong><p>${escapeHtml(summary.sourceSummary)}</p></div>` : ''}
      ${files.length ? `
        <div class="agent-input-block">
          <strong>上传资料</strong>
          <div class="agent-input-file-list">
            ${files.slice(0, 12).map(file => `
              <span title="${escapeHtml(file.name || '')}">
                ${escapeHtml(file.name || '未命名资料')} · ${escapeHtml(file.kindLabel || agentInputFileKindText(file.kind))} · ${escapeHtml(agentInputFormatBytes(file.size || 0))}
              </span>
            `).join('')}
          </div>
        </div>
      ` : ''}
      ${figmaPages.length ? `
        <div class="agent-input-block">
          <strong>采用的 Figma 页面</strong>
          <div class="agent-input-file-list">
            ${figmaPages.slice(0, 8).map(page => `<span>${escapeHtml(page.name || page.page_name || page.pageName || 'Figma 页面')}</span>`).join('')}
          </div>
        </div>
      ` : ''}
      ${!hasDetails ? '<div class="agent-input-empty">这条历史记录没有保存更多输入资料。</div>' : ''}
    </div>
  `;
}


async function loadAgentRuns(options = {}) {
  // round 4: 默认只拉最近 10 条 Agent Run，避免一次性渲染大量历史拖慢首屏
  const limit = Number(options.limit) > 0 ? Number(options.limit) : 10;
  const timeoutMs = Number(options.timeoutMs) > 0 ? Number(options.timeoutMs) : 15000;
  const pending = AppState.loading.agentRuns;
  if (pending?.promise) {
    if (Number(pending.limit || 0) >= limit) return pending.promise;
    return pending.promise.catch(() => {}).then(() => loadAgentRuns(options));
  }
  const request = (async () => {
  try {
    const url = limit ? `/agent-runs?limit=${encodeURIComponent(limit)}` : '/agent-runs';
    const data = await apiRequest(url, { timeoutMs });
    setAgentRuns(data.runs || [], limit);
    AppState.loaded.agentRuns = true;
    if (options.render !== false) renderAgentCenter();
    // round 4: 加载完成后再决定是否开启 Agent 轮询
    if (typeof maybeAdjustAgentPolling === 'function') {
      maybeAdjustAgentPolling(activeWorkflow);
    }
    return agentRuns;
  } catch(e) {
    AppState.loaded.agentRuns = false;
    throw e;
  }
  })();
  AppState.loading.agentRuns = { promise: request, limit };
  try {
    return await request;
  } finally {
    if (AppState.loading.agentRuns?.promise === request) AppState.loading.agentRuns = null;
  }
}

// round 4: 进入 Agent 类页面时调用，避免重复请求
function ensureAgentRunsLoaded(options = {}) {
  if (AppState.loading.agentRuns?.promise) return AppState.loading.agentRuns.promise;
  if (AppState.loaded.agentRuns) return Promise.resolve(agentRuns);
  return loadAgentRuns(options);
}

// round 4: 模型配置按需加载，只在“配置→模型配置”进入时拉一次
function ensureModelConfigLoaded() {
  if (AppState.loading.modelConfig) return AppState.loading.modelConfig;
  if (AppState.loaded.modelConfig) return Promise.resolve({ providers: aiProviders, router: aiModelRouter });
  if (typeof loadAiModelConfig !== 'function') return Promise.resolve();
  return loadAiModelConfig();
}

// round 4: 根据当前 Agent run 状态判断是否需要轮询。Agent 处于活跃状态才轮询；
// 进入 IDLE/DONE/FAILED/CANCELLED 等终态或离开 Agent 页时立即停止。
function maybeAdjustAgentPolling(sectionKey) {
  const isAgentSection = ['dashboard', 'agent', 'agent_history', 'agent_confirm'].includes(sectionKey);
  if (!isAgentSection) {
    if (typeof stopAgentPolling === 'function') stopAgentPolling();
    return;
  }
  const run = (typeof currentAgentRun === 'function' ? currentAgentRun() : agentCurrentRun) || agentCurrentRun;
  if (!run || !run.runId) {
    if (typeof stopAgentPolling === 'function') stopAgentPolling();
    return;
  }
  const TERMINAL = ['IDLE', 'DONE', 'FINISH', 'FAILED', 'CANCELLED', 'WAIT_CONFIRM', 'WAIT_CONFIRM_RUN', 'WAIT_CONFIRM_BUG'];
  if (TERMINAL.includes(run.status)) {
    if (typeof stopAgentPolling === 'function') stopAgentPolling();
  } else if (typeof startAgentPolling === 'function' && !AppState.polling.agentStatus) {
    startAgentPolling(run.runId);
  }
}

async function loadAgentRunsHistory() {
  // round 4: 历史页主动加载更多（最多 50 条），避免点击“查看历史”仍只看见 10 条
  const requestSeq = ++agentHistoryRequestSeq;
  renderAgentHistoryPage({ loading: true });
  try {
    await loadAgentRuns({ limit: 50, force: true, render: false, timeoutMs: 15000 });
    if (requestSeq !== agentHistoryRequestSeq || activeWorkflow !== 'agent_history') return;
    AppState.loaded.agentRuns = true;
    renderAgentHistoryPage();
  } catch (e) {
    if (requestSeq !== agentHistoryRequestSeq || activeWorkflow !== 'agent_history') return;
    showToast(e.message || '读取 Agent 历史失败，请确认后端接口已部署', 'error');
    renderAgentHistoryPage({ error: e.message || '读取 Agent 历史失败，请确认后端接口已部署' });
  }
}

function agentRunCardHtml(run, options = {}) {
  const steps = run.steps || [];
  const confirmations = run.pendingConfirmations || run.confirmations || [];
  const lastStep = steps.slice().reverse().find(step => step.status && step.status !== 'PENDING') || {};
  const riskConfirmation = confirmations.find(item => item && (item.type === 'high_risk_action' || item.riskDetail || item.riskSource || item.riskSnippet)) || {};
  const riskDetail = agentRiskDetailFrom(run, riskConfirmation);
  const mode = agentModeText(run.mode || run.options?.mode || '-');
  const target = run.target || run.options?.goal || run.goal || '未命名任务';
  const resultMeta = agentRunResultMeta(run);
  const status = agentRunDisplayStatusText(run, resultMeta);
  const canCancel = canOperateAgent() && !agentRunIsTerminal(run);
  const canDelete = hasPermission('ui.delete') && agentRunIsTerminal(run);
  const canRetry = canOperateAgent() && agentRunIsTerminal(run);
  const pill = agentRunPillClass(run);
  const cardStatus = agentRunCardStatusClass(run);
  const progress = agentRunProgressPct(run);
  const cardMessage = agentRunCardMessage(run, lastStep, resultMeta);
  const selectable = Boolean(options.selectable && canDelete && run.runId);
  const checked = selectable && agentHistorySelection.has(run.runId);
  const compact = Boolean(options.selectable);
  const openActions = `
    <button class="btn-sm" onclick="openAgentRunTrace(${jsArg(run.runId || '')})">查看轨迹</button>
    ${resultMeta.hasReportResult ? `<button class="btn-sm primary" onclick="openAgentRunReport(${jsArg(run.runId || '')})">查看报告</button>` : ''}
  `;
  return `
    <div class="workflow-card agent-run-history-card ${escapeHtml(cardStatus)}${compact ? ' agent-history-compact' : ''}">
      <div class="agent-run-card-head">
        <div class="agent-run-card-select">
          ${selectable ? `<input type="checkbox" aria-label="选择运行记录 ${escapeHtml(run.runId)}" ${checked ? 'checked' : ''} onchange="toggleAgentHistorySelection(${jsArg(run.runId)}, this.checked)">` : ''}
          <span class="status-pill ${escapeHtml(pill)}">${escapeHtml(status)}</span>
        </div>
        <span class="agent-run-card-time muted mono" title="${escapeHtml(agentRunDisplayTime(run))}">${escapeHtml(agentRunDisplayTime(run))}</span>
      </div>
      <div class="agent-run-title" title="${escapeHtml(String(target))}">${escapeHtml(String(target).slice(0, 80))}</div>
      ${compact ? `<div class="agent-history-open-actions">${openActions}</div><details class="agent-history-details" data-history-run="${escapeHtml(run.runId || '')}"><summary>运行详情与操作</summary>` : ''}
      ${agentRunResultSummaryHtml(run)}
      <div class="agent-run-progress"><div style="width:${Math.max(0, Math.min(100, progress))}%;background:${escapeHtml(agentRunProgressColor(run))};"></div></div>
      <div class="agent-run-meta">
        <span>模式：${escapeHtml(mode)}</span>
        <span>${escapeHtml(agentRunStepFieldLabel(run))}：${escapeHtml(agentStepLabel(run.currentStep))}</span>
      </div>
      ${agentInputSummaryHtml(run, { compact: true, collapsed: true })}
      ${cardMessage ? `<div class="agent-run-summary">${escapeHtml(cardMessage)}</div>` : ''}
      ${agentRiskDetailHtml(riskDetail, { compact: true })}
      ${confirmations.length ? `<div class="generate-hint warn">待确认 ${confirmations.length} 项：${escapeHtml(confirmations.map(item => item.title || item.type || '确认项').join('、'))}</div>` : ''}
      <div class="workflow-card-actions">
        ${compact ? '' : openActions}
        ${options.confirm && canOperateAgent() ? `<button class="btn-sm success" onclick="openAgentRunTrace(${jsArg(run.runId || '')}, 'dashboard')">处理确认</button>` : ''}
        ${canRetry ? `<button class="btn-sm" onclick="retryAgentRunById(${jsArg(run.runId || '')})">重试</button>` : ''}
        ${canCancel ? `<button class="btn-sm danger" onclick="cancelAgentRunById(${jsArg(run.runId || '')})">取消运行</button>` : ''}
        ${canDelete ? `<button class="btn-sm danger" onclick="deleteAgentRunById(${jsArg(run.runId || '')})">删除记录</button>` : ''}
      </div>
      ${compact ? '</details>' : ''}
    </div>
  `;
}

function agentRunDisplayStatusText(run, resultMeta = agentRunResultMeta(run)) {
  if (agentRunStatus(run) === 'CANCELLED') return agentStatusText('CANCELLED');
  if (agentRunHasBlockingFailureWithoutResult(run)) return '失败';
  return resultMeta.hasReportResult ? resultMeta.label : agentStatusText(run?.status);
}

function agentRunLoadingHtml(text = '正在刷新 Agent 运行记录...') {
  return `<div class="workflow-card agent-run-history-card">
    <div class="loading-inline"><span class="spinner"></span>${escapeHtml(text)}</div>
  </div>`;
}

function agentRunErrorHtml(message = '读取 Agent 历史失败，请确认后端接口已部署') {
  return `<div class="workflow-card agent-run-history-card failed">
    <div class="agent-run-card-head">
      <span class="status-pill warn">加载失败</span>
      <span class="muted">运行记录没有刷新成功</span>
    </div>
    <div class="agent-run-title">无法加载 Agent 运行记录</div>
    <div class="agent-run-summary">${escapeHtml(message)}</div>
    <div class="workflow-card-actions">
      <button class="btn-sm primary" onclick="loadAgentRunsHistory()">重试</button>
      <button class="btn-sm" onclick="activateWorkflow('dashboard')">返回Agent 调试</button>
    </div>
  </div>`;
}

function agentHistoryStatusKey(run) {
  const status = String(run?.status || '').toUpperCase();
  const result = agentRunResultMeta(run || {});
  if (/^WAIT_CONFIRM/.test(status)) return 'confirm';
  if (!agentRunIsTerminal(run || {})) return 'running';
  if (status === 'CANCELLED') return 'cancelled';
  if (result.outcome === 'failed') return 'failed';
  if (result.outcome === 'partial') return 'partial';
  if (agentRunHasBlockingFailureWithoutResult(run)) return 'failed';
  if (result.outcome === 'passed' || ['DONE', 'SUCCESS', 'COMPLETED'].includes(status)) return 'success';
  return 'failed';
}

function filterAgentRuns(rows = agentRuns) {
  const query = String(agentHistoryFilters.query || '').trim().toLowerCase();
  return (Array.isArray(rows) ? rows : []).filter(run => {
    const mode = String(run.mode || run.options?.mode || '').toUpperCase();
    if (agentHistoryFilters.status !== 'all' && agentHistoryStatusKey(run) !== agentHistoryFilters.status) return false;
    if (agentHistoryFilters.mode !== 'all' && mode !== agentHistoryFilters.mode) return false;
    if (!query) return true;
    const resultMeta = agentRunResultMeta(run);
    const text = [
      run.runId, run.target, run.goal, run.appName, run.appPackage, mode,
      agentModeText(mode), agentStatusText(run.status), agentRunCardMessage(run, {}, resultMeta),
      resultMeta.label, resultMeta.score, resultMeta.details, resultMeta.orchestrationLabel,
      resultMeta.smokeAllFailed ? '冒烟全失败' : '',
      resultMeta.scriptFailed ? '脚本问题' : '',
      resultMeta.productFailed ? '产品缺陷' : '',
      resultMeta.unknownFailed ? '待确认' : '',
      resultMeta.recovered ? '修复恢复' : ''
    ]
      .filter(Boolean).join(' ').toLowerCase();
    return text.includes(query);
  });
}

function setAgentHistoryFilter(key, value) {
  if (!['query', 'status', 'mode'].includes(key)) return;
  agentHistoryFilters[key] = String(value || '');
  agentHistoryFilters.page = 1;
  if (key !== 'query') {
    renderAgentHistoryPage();
    return;
  }
  if (agentHistoryFilterTimer) clearTimeout(agentHistoryFilterTimer);
  agentHistoryFilterTimer = setTimeout(() => {
    if (activeWorkflow !== 'agent_history') return;
    renderAgentHistoryPage();
  }, 180);
}

function setAgentHistoryPage(page) {
  agentHistoryFilters.page = Math.max(1, Number(page) || 1);
  renderAgentHistoryPage();
}

function toggleAgentHistorySelection(runId, checked) {
  if (!runId) return;
  if (checked) agentHistorySelection.add(runId);
  else agentHistorySelection.delete(runId);
  renderAgentHistoryPage();
}

function toggleAgentHistoryPageSelection(runIds = []) {
  const ids = (Array.isArray(runIds) ? runIds : []).filter(Boolean);
  const shouldSelect = ids.some(id => !agentHistorySelection.has(id));
  ids.forEach(id => shouldSelect ? agentHistorySelection.add(id) : agentHistorySelection.delete(id));
  renderAgentHistoryPage();
}

function clearAgentHistorySelection() {
  agentHistorySelection.clear();
  renderAgentHistoryPage();
}

async function deleteSelectedAgentRuns() {
  const selected = Array.from(agentHistorySelection).filter(runId => {
    const run = agentRuns.find(item => item.runId === runId);
    return run && agentRunIsTerminal(run);
  });
  if (!selected.length) {
    showToast('请先选择可删除的终态运行记录', 'warn');
    return;
  }
  if (!confirm(`确认批量删除 ${selected.length} 条 Agent 运行记录？\n只会移除运行历史，不会删除已生成的 YAML、报告或脑图文件。`)) return;
  let deleted = 0;
  const failed = [];
  for (const runId of selected) {
    try {
      await apiRequest(`/agent-runs/${encodeURIComponent(runId)}`, { method: 'DELETE' });
      agentRuns = agentRuns.filter(run => run.runId !== runId);
      agentHistorySelection.delete(runId);
      deleted += 1;
    } catch (e) {
      failed.push(runId);
    }
  }
  if (agentCurrentRun && !agentRuns.some(run => run.runId === agentCurrentRun.runId)) {
    agentCurrentRun = null;
    AppState.currentAgentRun = null;
  }
  renderAgentHistoryPage();
  if (failed.length) showToast(`已删除 ${deleted} 条，${failed.length} 条删除失败`, 'warn');
  else showToast(`已删除 ${deleted} 条运行记录`, 'success');
}

function agentHistoryPager(total, page, pages) {
  if (total <= AGENT_HISTORY_PAGE_SIZE) return '';
  return `<div class="management-pager agent-history-pager">
    <span>共 ${total} 条 · 第 ${page}/${pages} 页</span>
    <div>
      <button class="btn-sm" onclick="setAgentHistoryPage(${page - 1})" ${page <= 1 ? 'disabled' : ''}>上一页</button>
      <button class="btn-sm" onclick="setAgentHistoryPage(${page + 1})" ${page >= pages ? 'disabled' : ''}>下一页</button>
    </div>
  </div>`;
}

function renderAgentHistoryPage(options = {}) {
  const area = document.getElementById('editor-area');
  if (!area) return;
  const expanded = new Set([...area.querySelectorAll('[data-history-run][open]')].map(detail => detail.dataset.historyRun));
  const search = document.getElementById('agent-history-search');
  const searchSelection = search && document.activeElement === search
    ? { start: search.selectionStart, end: search.selectionEnd, direction: search.selectionDirection }
    : null;
  const loading = Boolean(options.loading);
  const error = String(options.error || '').trim();
  const filteredRuns = filterAgentRuns();
  const totalPages = Math.max(1, Math.ceil(filteredRuns.length / AGENT_HISTORY_PAGE_SIZE));
  agentHistoryFilters.page = Math.min(Math.max(1, agentHistoryFilters.page), totalPages);
  const start = (agentHistoryFilters.page - 1) * AGENT_HISTORY_PAGE_SIZE;
  const visibleRuns = filteredRuns.slice(start, start + AGENT_HISTORY_PAGE_SIZE);
  const selectableIds = visibleRuns.filter(agentRunIsTerminal).map(run => run.runId).filter(Boolean);
  const selectedCount = agentHistorySelection.size;
  const historyHtml = visibleRuns.length
    ? visibleRuns.map(run => agentRunCardHtml(run, { selectable: true })).join('')
    : (error ? agentRunErrorHtml(error) : (loading ? agentRunLoadingHtml() : (agentHistoryFilters.query || agentHistoryFilters.status !== 'all'
      ? '<div class="empty-state"><div class="empty-state-icon">🔍</div><h3 class="empty-state-title">没有匹配的运行记录</h3><p class="empty-state-desc">请调整关键词或状态筛选后重试。</p></div>'
      : canOperateAgent() ? renderEmptyState('agent_history') : '<p class="identity-empty">暂无可查看的运行记录</p>')));
  activeWorkspaceMode = 'agent-history';
  resetYamlToolbarForManager();
  document.getElementById('toolbar-path').innerHTML = '<span>⌂</span> Agent 运行记录';
  document.getElementById('toolbar-help').textContent = '查看 Agent 历史运行、状态、进度和最后一步摘要。';
  document.getElementById('file-info').textContent = error ? 'Agent 运行记录刷新失败' : (loading ? 'Agent 运行记录刷新中' : `Agent 运行记录 ${filteredRuns.length}/${agentRuns.length} 条`);
  area.className = 'editor-area';
  area.innerHTML = `
    <div class="workflow-guide">
      <div class="workflow-hero">
        <div class="workflow-kicker">Agent 运行记录 · 运行轨迹 / 产物 / 失败诊断</div>
        <h2>Agent 运行记录</h2>
        <p>这里集中查看最近 Agent 任务。点“查看轨迹”会打开Agent 调试，并显示该任务的状态、时间线和产物。</p>
        <div class="workflow-card-actions">
          <button class="btn-sm primary" onclick="loadAgentRunsHistory()">刷新历史</button>
          ${canOperateAgent() ? '<button class="btn-sm" onclick="activateWorkflow(\'dashboard\')">返回Agent 调试</button>' : ''}
        </div>
      </div>
      ${canOperateAgent() ? '' : `<p class="identity-muted">${escapeHtml(agentAccessReason())}</p>`}
      <div class="management-filter-bar">
        <input id="agent-history-search" type="search" value="${escapeHtml(agentHistoryFilters.query)}" placeholder="搜索任务、应用或结果" oninput="setAgentHistoryFilter('query', this.value)">
        <select onchange="setAgentHistoryFilter('status', this.value)">
          <option value="all" ${agentHistoryFilters.status === 'all' ? 'selected' : ''}>全部状态</option>
          <option value="success" ${agentHistoryFilters.status === 'success' ? 'selected' : ''}>通过</option>
          <option value="partial" ${agentHistoryFilters.status === 'partial' ? 'selected' : ''}>部分通过</option>
          <option value="failed" ${agentHistoryFilters.status === 'failed' ? 'selected' : ''}>失败</option>
          <option value="running" ${agentHistoryFilters.status === 'running' ? 'selected' : ''}>运行中</option>
          <option value="confirm" ${agentHistoryFilters.status === 'confirm' ? 'selected' : ''}>待确认</option>
          <option value="cancelled" ${agentHistoryFilters.status === 'cancelled' ? 'selected' : ''}>已取消</option>
        </select>
        <select onchange="setAgentHistoryFilter('mode', this.value)">
          <option value="all" ${agentHistoryFilters.mode === 'all' ? 'selected' : ''}>全部模式</option>
          <option value="AUTO_SAFE" ${agentHistoryFilters.mode === 'AUTO_SAFE' ? 'selected' : ''}>安全自动</option>
          <option value="FULL_AUTO" ${agentHistoryFilters.mode === 'FULL_AUTO' ? 'selected' : ''}>全自动</option>
          <option value="ANALYZE_ONLY" ${agentHistoryFilters.mode === 'ANALYZE_ONLY' ? 'selected' : ''}>只分析</option>
        </select>
        <span class="management-filter-count">显示 ${visibleRuns.length}/${filteredRuns.length} 条</span>
        <button class="btn-sm" onclick='toggleAgentHistoryPageSelection(${JSON.stringify(selectableIds)})' ${selectableIds.length ? '' : 'disabled'}>${selectableIds.length && selectableIds.every(id => agentHistorySelection.has(id)) ? '取消本页选择' : '选择当前页'}</button>
        <button class="btn-sm" onclick="clearAgentHistorySelection()" ${selectedCount ? '' : 'disabled'}>清空选择</button>
        <button class="btn-sm danger" onclick="deleteSelectedAgentRuns()" ${selectedCount ? '' : 'disabled'}>批量删除${selectedCount ? `（${selectedCount}）` : ''}</button>
      </div>
      <div class="workflow-grid history-grid agent-history-list">
        ${historyHtml}
      </div>
      ${agentHistoryPager(filteredRuns.length, agentHistoryFilters.page, totalPages)}
    </div>
  `;
  for (const detail of area.querySelectorAll('[data-history-run]')) detail.open = expanded.has(detail.dataset.historyRun);
  if (searchSelection) {
    const input = document.getElementById('agent-history-search');
    input?.focus({ preventScroll: true });
    input?.setSelectionRange(searchSelection.start, searchSelection.end, searchSelection.direction);
  }
}

async function renderAgentConfirmPage(options = {}) {
  const refresh = options.refresh !== false;
  if (refresh) {
    renderAgentConfirmPage({ refresh: false, loading: true });
    try {
      await loadAgentRuns({ limit: 50, force: true });
      AppState.loaded.agentRuns = true;
    } catch (e) {
      showToast(e.message || '读取待确认项失败，请确认后端接口已部署', 'error');
    }
    return renderAgentConfirmPage({ refresh: false });
  }
  const area = document.getElementById('editor-area');
  if (!area) return;
  const loading = Boolean(options.loading);
  const pending = agentRuns.filter(run => {
    const confirmations = run.pendingConfirmations || run.confirmations || [];
    return confirmations.length || /^WAIT_CONFIRM/.test(run.status || '');
  });
  const confirmHtml = pending.length
    ? pending.map(run => agentRunCardHtml(run, { confirm: true })).join('')
    : (loading ? agentRunLoadingHtml('正在刷新待确认项...') : renderEmptyState('agent_confirm'));
  activeWorkspaceMode = 'agent-confirm';
  resetYamlToolbarForManager();
  document.getElementById('toolbar-path').innerHTML = '<span>⌂</span> 待我确认';
  document.getElementById('toolbar-help').textContent = 'YAML 草稿、平台级写操作、执行 Sonic 套件和提交飞书缺陷会在这里等待确认；Runner 测试机业务风险只提醒不阻断。';
  document.getElementById('file-info').textContent = loading ? '待确认项刷新中' : `待确认 ${pending.length} 项`;
  area.className = 'editor-area';
  area.innerHTML = `
    <div class="workflow-guide">
      <div class="workflow-hero">
        <div class="workflow-kicker">人工确认中心 · 草稿确认 / 平台级高风险 / 缺陷提交</div>
        <h2>待我确认</h2>
        <p>Agent 只有在这里获得明确确认后，才会继续处理 YAML 草稿、平台级写操作、Sonic 套件或缺陷草稿；测试机业务风险不在这里阻断。</p>
        <div class="workflow-card-actions">
          <button class="btn-sm primary" onclick="renderAgentConfirmPage()">刷新确认项</button>
          <button class="btn-sm" onclick="activateWorkflow('dashboard')">返回Agent 调试</button>
        </div>
      </div>
      <div class="workflow-grid history-grid">
        ${confirmHtml}
      </div>
    </div>
  `;
}

async function selectAgentRun(runId) {
  const selectionSeq = ++agentRunSelectionSeq;
  const run = agentRuns.find(item => item.runId === runId);
  if (!run) {
    showToast('未找到Agent 运行记录', 'error');
    return;
  }
  agentCurrentRun = normalizeAgentRun(run);
  AppState.currentAgentRun = agentCurrentRun;
  renderAgentCenter();
  showToast('已载入Agent轨迹', 'success');
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}`, { timeoutMs: 15000 });
    const detail = normalizeAgentRun(data.run || data);
    if (selectionSeq !== agentRunSelectionSeq || detail?.runId !== runId) return;
    if (!detail) return;
    agentCurrentRun = detail;
    AppState.currentAgentRun = agentCurrentRun;
    mergeAgentRun(detail, 50);
    renderAgentPageAfterRunUpdate();
  } catch (e) {
    if (selectionSeq !== agentRunSelectionSeq) return;
    showToast(`已显示历史摘要，完整轨迹${e.message ? `加载失败：${e.message}` : '加载失败，请稍后重试'}`, 'warn');
  }
}

async function openAgentRunTrace(runId, workflow = 'dashboard') {
  if (!canOperateAgent()) {
    const area = document.getElementById('editor-area');
    area.innerHTML = '<div class="identity-center" id="agent-readonly-record"><p role="status">正在加载运行记录...</p></div>';
    const record = area.firstElementChild;
    try {
      const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}`, { timeoutMs: 15000 });
      if (!record.isConnected) return;
      const run = normalizeAgentRun(data.run || data);
      record.innerHTML = `<h2>${escapeHtml(run.target || run.goal || '运行记录')}</h2><p class="identity-muted">${escapeHtml(agentAccessReason())}</p>${agentRunResultSummaryHtml(run)}${agentInputSummaryHtml(run, { compact: true, collapsed: true })}${agentProgressHtml(run)}<button class="btn-sm" type="button" onclick="loadAgentRunsHistory()">返回运行记录</button>`;
    } catch (error) { if (record.isConnected) record.innerHTML = `<p role="alert">${escapeHtml(error.message)}</p><button class="btn-sm" type="button" onclick="loadAgentRunsHistory()">返回运行记录</button>`; }
    return;
  }
  await activateWorkflow(workflow);
  await selectAgentRun(runId);
}

async function openAgentRunReport(runId) {
  agentActiveTab = 'report';
  await openAgentRunTrace(runId, 'dashboard');
}

async function retryAgentRunById(runId) {
  if (!canOperateAgent()) { showToast(agentAccessReason(), 'error'); return; }
  if (!runId) return;
  if (!confirm(`确认重试 Agent 任务 ${runId}？\n会使用原始输入重新创建一个新运行，旧记录和旧报告会保留。`)) return;
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}/retry`, {
      method: 'POST',
      body: { sourceRunId: runId }
    });
    const retryRun = normalizeAgentRun(data.run || data);
    if (!retryRun?.runId) {
      showToast('重试已提交，但没有返回新运行编号', 'warn');
      await loadAgentRuns({ limit: 50, force: true });
      return;
    }
    agentCurrentRun = retryRun;
    AppState.currentAgentRun = retryRun;
    mergeAgentRun(retryRun, 50);
    startAgentPolling(retryRun.runId);
    showToast(`✓ 已创建重试任务：${retryRun.runId}`, 'success');
    await openAgentRunTrace(retryRun.runId, 'dashboard');
  } catch(e) {
    showToast(e.message || '重试 Agent 失败', 'error');
  }
}

function renderAgentPageAfterRunUpdate() {
  renderAgentCenter();
  if (['ai_practice','mobile_tracking'].includes(activeWorkflow) || (typeof isUiSimpleWorkflow === 'function' && isUiSimpleWorkflow(activeWorkflow))) {
    if (typeof updateNavigationBadges === 'function') updateNavigationBadges();
    return;
  }
  if (activeWorkflow === 'agent_history') {
    renderAgentHistoryPage();
    return;
  }
  if (activeWorkflow === 'agent_confirm') {
    renderAgentConfirmPage({ refresh: false });
    return;
  }
  if (activeWorkflow === 'agent' || activeWorkflow === 'dashboard') {
    if (document.getElementById('agent-goal') && typeof updateAgentWorkbenchDynamic === 'function') {
      updateAgentWorkbenchDynamic();
    } else {
      showAgentWorkbench();
    }
    return;
  }
  if (typeof renderActiveWorkflowPage === 'function') {
    renderActiveWorkflowPage({ refresh: false });
  } else if (typeof renderJobs === 'function') {
    renderJobs();
  }
}

async function confirmAgentStep(runId, confirmationId, decision='confirmed') {
  if (!canOperateAgent()) { showToast(agentAccessReason(), 'error'); return; }
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}/confirm`, {
      method: 'POST',
      body: { confirmationId, decision, action: decision }
    });
    const confirmedRun = normalizeAgentRun(data.run || data);
    if (confirmedRun) {
      mergeAgentRun(confirmedRun, 50);
      if (!agentCurrentRun?.runId || agentCurrentRun.runId === confirmedRun.runId) {
        agentCurrentRun = confirmedRun;
        AppState.currentAgentRun = agentCurrentRun;
      }
      showToast('✓ 已确认', 'success');
      stopAgentPollingIfDone(confirmedRun);
    }
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    showToast(e.message || '确认失败', 'error');
  }
}

async function cancelAgentRunById(runId) {
  if (!runId) return;
  if (!confirm(`确认取消Agent 任务 ${runId}？`)) return;
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
      body: { reason: 'manual' }
    });
    const cancelledRun = normalizeAgentRun(data.run || data);
    if (cancelledRun) {
      mergeAgentRun(cancelledRun, 50);
      if (agentCurrentRun?.runId === cancelledRun.runId) {
        agentCurrentRun = cancelledRun;
        AppState.currentAgentRun = agentCurrentRun;
      }
      showToast(data.execution_stop_notice || '平台已停止 Agent 后续步骤；若 Runner 已开始执行，设备动作可能继续至结束。', 'success');
    }
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    showToast(e.message || '取消失败', 'error');
  }
}

async function deleteAgentRunById(runId) {
  if (!runId) return;
  if (!confirm(`确认删除Agent 运行记录 ${runId}？\n删除后只会从运行历史中移除，不会删除已生成的 YAML、报告或脑图文件。`)) return;
  try {
    await apiRequest(`/agent-runs/${encodeURIComponent(runId)}`, {
      method: 'DELETE'
    });
    agentRuns = agentRuns.filter(run => run.runId !== runId);
    if (agentCurrentRun?.runId === runId) {
      agentCurrentRun = null;
      AppState.currentAgentRun = null;
    }
    showToast('✓ 已删除运行记录', 'success');
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    showToast(e.message || '删除运行记录失败', 'error');
  }
}

async function refreshAgentRun(runId) {
  if (!runId) return null;
  // If this polling callback is for an old run that's no longer current, stop it
  const currentRunId = agentCurrentRun?.runId;
  if (currentRunId && runId !== currentRunId) {
    return null;
  }
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(runId)}`);
    const run = normalizeAgentRun(data.run || data);
    if (agentCurrentRun?.runId && agentCurrentRun.runId !== runId) return null;
    if (run) {
      agentCurrentRun = run;
      mergeAgentRun(run, 50);
      stopAgentPollingIfDone(run);
      renderAgentPageAfterRunUpdate();
    }
    return run;
  } catch(e) {
    if (activeWorkflow === 'agent' || activeWorkflow === 'dashboard') showToast(e.message || '刷新 Agent 状态失败', 'error');
    return null;
  }
}

async function refreshAgentRuns(showMessage=false) {
  try {
    const data = await apiRequest('/agent-runs', { timeoutMs: 15000 });
    setAgentRuns(data.runs || [], 50);
    if (showMessage) showToast('✓ Agent 历史已刷新', 'success');
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    if (showMessage) showToast(e.message || '读取 Agent 历史失败，请确认后端接口已部署', 'error');
  }
}

async function confirmAgentRun(action='CONTINUE', confirmationId='', extra={}) {
  if (!canOperateAgent()) { showToast(agentAccessReason(), 'error'); return; }
  const run = currentAgentRun();
  if (!run?.runId) return;
  if (!(run.pendingConfirmations || []).length && !/^WAIT_CONFIRM/.test(run.status)) {
    showToast('没有可处理的待确认项，请查看诊断后新建重试；旧记录不会被改成成功。', 'warn');
    return;
  }
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(run.runId)}/confirm`, {
      method: 'POST',
      body: {confirmationId, action, decision: action, comment: action, ...(extra || {})}
    });
    agentCurrentRun = normalizeAgentRun(data.run || data);
    if (agentCurrentRun) {
      mergeAgentRun(agentCurrentRun, 50);
    }
    showToast('✓ 已记录确认', 'success');
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    showToast(e.message || '确认失败', 'error');
  }
}

async function cancelAgentRun() {
  const run = currentAgentRun();
  if (!run?.runId) return;
  if (!confirm(`确认取消Agent 任务 ${run.runId}？`)) return;
  try {
    const data = await apiRequest(`/agent-runs/${encodeURIComponent(run.runId)}/cancel`, {
      method: 'POST',
      body: {reason: 'manual'}
    });
    agentCurrentRun = normalizeAgentRun(data.run || data);
    if (agentCurrentRun) {
      mergeAgentRun(agentCurrentRun, 50);
    }
    showToast(data.execution_stop_notice || '平台已停止 Agent 后续步骤；若 Runner 已开始执行，设备动作可能继续至结束。', 'success');
    renderAgentPageAfterRunUpdate();
  } catch(e) {
    showToast(e.message || '取消失败', 'error');
  }
}

async function copyAgentArtifact() {
  const text = agentArtifactText(agentActiveTab, currentAgentRun());
  try {
    await copyText(text);
    showToast('✓ 当前 Agent 产物已复制', 'success');
  } catch(e) {
    showToast('复制失败，请手动选择文本', 'error');
  }
}

async function downloadAgentYaml() {
  const run = currentAgentRun();
  const artifacts = run?.artifacts || {};
  let yaml = firstArtifactValue(artifacts.generatedYaml, artifacts.yamlDraft, artifacts.yaml);
  let downloadedCount = yaml ? 1 : 0;
  let missingCount = 0;
  if (!yaml) {
    const refs = agentYamlRefsFromArtifacts(artifacts);
    const chunks = [];
    for (const ref of refs) {
      let content = typeof ref.content === 'string' && ref.content.trim() ? ref.content : '';
      const mod = ref.module || '';
      const file = ref.file || ref.name || '';
      if (!content && mod && file && typeof apiTextRequest === 'function') {
        try {
          content = await apiTextRequest(`/file?module=${encodeURIComponent(mod)}&file=${encodeURIComponent(file)}`);
        } catch {
          content = '';
        }
      }
      if (content && content.trim()) {
        chunks.push(`# ${[mod, file].filter(Boolean).join('/') || ref.path || 'YAML'}\n${content.trim()}`);
      }
    }
    if (chunks.length) {
      yaml = chunks.join('\n\n---\n\n');
      downloadedCount = chunks.length;
      missingCount = Math.max(0, refs.length - chunks.length);
    } else if (refs.length) {
      showToast('历史 YAML 文件已被清理，无法下载真实脚本；仍可在 YAML 产物中查看文件索引和校验记录。', 'error');
      return false;
    }
  }
  if (!yaml || String(yaml).includes('暂无 Midscene YAML')) {
    showToast('暂无可下载 YAML', 'error');
    return false;
  }
  const blob = new Blob([String(yaml)], {type: 'text/yaml;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${safeFilename(run?.options?.goal || run?.target || 'agent-yaml')}.yaml`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  if (missingCount) {
    showToast(`已下载 ${downloadedCount} 份仍存在的 YAML；另有 ${missingCount} 份历史文件已清理。`, 'warn');
  } else {
    showToast(`✓ 已下载 ${downloadedCount} 份 YAML`, 'success');
  }
  return true;
}

function safeFilename(text) {
  return String(text || 'agent-yaml').replace(/[\\/:*?"<>|\s]+/g, '-').replace(/-+/g, '-').slice(0, 80) || 'agent-yaml';
}

function openAgentYamlTab() {
  agentActiveTab = 'yaml';
  if (activeWorkflow !== 'agent') activateWorkflow('agent');
  else showAgentWorkbench();
}

function openAgentBugTab() {
  agentActiveTab = 'bug';
  if (activeWorkflow !== 'agent') activateWorkflow('agent');
  else showAgentWorkbench();
}

function renderArtifactItem(label, valueText, data, tabKey) {
  const hasData = !!(data || valueText);
  const displayValue = hasData ? (valueText || '已生成') : '未生成';
  // 只要有 tabKey 且有数据（displayValue 不是 '未生成'），就可点击
  const isLinkable = tabKey && displayValue !== '未生成';
  return `
    <div class="artifact-item">
      <span>${label}</span>
      ${isLinkable ? `<a href="#" onclick="event.preventDefault();agentActiveTab='${tabKey}';showAgentWorkbench();">${escapeHtml(String(displayValue).slice(0, 60))}</a>` : `<span>${escapeHtml(String(displayValue).slice(0, 60))}</span>`}
    </div>
  `;
}

const CONFIRM_CARD_META = {
  case_retrieval_confirm: { label: '确认复用用例', icon: '🔎', highRisk: false, viewTab: 'cases' },
  case_match_uncertain: { label: '确认用例来源', icon: '❔', highRisk: false, viewTab: 'cases' },
  generated_yaml_draft: { label: '确认 YAML 草稿', icon: '📝', highRisk: false, viewTab: 'yaml' },
  high_risk_action: { label: '平台级高风险', icon: '⚠️', highRisk: true, viewTab: 'plan' },
  apply_repair: { label: 'YAML 修复草稿', icon: '🛠', highRisk: false, viewTab: 'repair' },
  confirm_apply_yaml: { label: 'YAML 修复草稿', icon: '🛠', highRisk: false, viewTab: 'repair' },
  confirm_baseline_update: { label: '覆盖基线', icon: '📌', highRisk: true, viewTab: 'yaml' },
  bug_draft: { label: '飞书缺陷', icon: '🐞', highRisk: false, viewTab: 'bug' },
  confirm_before_run: { label: '人工复核', icon: '👀', highRisk: false, viewTab: 'plan' }
};

function confirmCandidateListHtml(run, pc) {
  const retrieval = (run && run.artifacts && run.artifacts.caseRetrieval) || {};
  const candidate = (pc && pc.candidate) || {};
  const pcId = pc && pc.id ? String(pc.id) : '';
  const candidates = Array.isArray(retrieval.candidates) && retrieval.candidates.length
    ? retrieval.candidates
    : (Array.isArray(pc && pc.candidates) && pc.candidates.length ? pc.candidates
    : (candidate.file_name || candidate.rel_path ? [candidate] : []));
  const keywords = []
    .concat(retrieval.matchedKeywords || [])
    .concat(candidate.matchedKeywords || candidate.matched_keywords || []);
  const uniqueKeywords = [...new Set(keywords.filter(Boolean).map(String))];
  const keywordHtml = uniqueKeywords.length
    ? `<div class="confirm-keywords"><b>命中关键词</b>${uniqueKeywords.slice(0, 8).map(k => `<span>${escapeHtml(k)}</span>`).join('')}</div>`
    : '<div class="confirm-keywords muted"><b>命中关键词</b><span>未命中明确关键词，建议先查看候选用例</span></div>';
  const candidateHtml = candidates.slice(0, 20).map((item, index) => {
    const path = item.rel_path || [item.dir_name, item.file_name].filter(Boolean).join('/');
    const confidence = item.confidence != null ? `置信度 ${item.confidence}` : '';
    const reasons = item.reasons || item.reason || [];
    const reasonText = Array.isArray(reasons) ? reasons.join('；') : String(reasons || '');
    const inputId = `confirm-candidate-${pcId}-${index}`;
    return `
      <li>
        <label for="${escapeHtml(inputId)}">
          <input id="${escapeHtml(inputId)}" type="checkbox" data-confirm-candidate="${escapeHtml(pcId)}" value="${escapeHtml(path || '')}" checked>
          <span class="confirm-candidate-main">
            <strong>${index + 1}. ${escapeHtml(path || '候选用例')}</strong>
            ${confidence ? `<span>${escapeHtml(confidence)}</span>` : ''}
            ${reasonText ? `<em>${escapeHtml(reasonText.slice(0, 160))}</em>` : ''}
          </span>
        </label>
      </li>
    `;
  }).join('');
  const decision = retrieval.decision || pc.action || '-';
  const confidence = retrieval.confidence != null ? retrieval.confidence : (candidate.confidence != null ? candidate.confidence : '-');
  return `
    <div class="confirm-decision-box">
      <div><b>需要你确认的是：</b>是否复用下面匹配到的已有 YAML，而不是重新生成新脚本。</div>
      <div class="confirm-mini-grid">
        <span>推荐动作</span><strong>${escapeHtml(decision)}</strong>
        <span>置信度</span><strong>${escapeHtml(String(confidence))}</strong>
        <span>执行范围</span><strong>${escapeHtml(String(retrieval.scope || candidate.scope || run?.scope || '-'))}</strong>
      </div>
      ${keywordHtml}
      ${candidateHtml ? `<div class="confirm-select-actions">
        <button class="btn-xs" type="button" onclick="setConfirmCandidateSelection('${escapeHtml(pcId)}', true)">全选</button>
        <button class="btn-xs" type="button" onclick="setConfirmCandidateSelection('${escapeHtml(pcId)}', false)">清空</button>
        <span>只勾选这次要回归的用例</span>
      </div>` : ''}
      ${candidateHtml ? `<ul class="confirm-candidates">${candidateHtml}</ul>` : ''}
    </div>
  `;
}

function confirmCandidateSelector(pcId) {
  const raw = String(pcId || '');
  const escaped = window.CSS && CSS.escape
    ? CSS.escape(raw)
    : raw.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  return `input[data-confirm-candidate="${escaped}"]`;
}

function selectedConfirmCandidatePaths(pcId) {
  return Array.from(document.querySelectorAll(confirmCandidateSelector(pcId)))
    .filter(item => item.checked)
    .map(item => item.value)
    .filter(Boolean);
}

function setConfirmCandidateSelection(pcId, checked) {
  document.querySelectorAll(confirmCandidateSelector(pcId)).forEach(item => {
    item.checked = !!checked;
  });
}

function renderConfirmCard(run, pc) {
  const type = pc && pc.type ? String(pc.type) : 'confirm_before_run';
  const meta = CONFIRM_CARD_META[type] || { label: type, icon: '❓', highRisk: false, viewTab: 'plan' };
  const isHighRisk = !!meta.highRisk || (run && String(run.riskLevel || '').toLowerCase() === 'high');
  const message = pc && pc.message ? String(pc.message) : '';
  const createdAt = pc && pc.createdAt ? String(pc.createdAt).replace('T', ' ').slice(0, 19) : '';
  const pcId = pc && pc.id ? String(pc.id) : '';
  const viewTab = meta.viewTab || 'plan';
  const skipAction = type === 'apply_repair' || type === 'confirm_apply_yaml' ? 'SKIP_REPAIR'
    : (type === 'bug_draft' ? 'SKIP_BUG'
    : (type === 'case_retrieval_confirm' || type === 'case_match_uncertain' ? 'GENERATE_YAML_DRAFT'
    : 'SKIP'));
  const okAction = type === 'apply_repair' || type === 'confirm_apply_yaml' ? 'APPLY_REPAIR_AND_RERUN'
    : (type === 'bug_draft' ? 'CONFIRM_BUG_DRAFT'
    : (type === 'confirm_baseline_update' ? 'APPLY_BASELINE'
    : (type === 'case_retrieval_confirm' || type === 'case_match_uncertain' ? 'CONFIRM_CASE_REUSE'
    : (type === 'generated_yaml_draft' ? 'CONFIRM_YAML_DRAFT'
    : 'CONTINUE'))));

  // Risk details: pending action, risk keyword, impact
  const pendingAction = pc && pc.pendingAction ? pc.pendingAction
    : (pc && pc.summary ? pc.summary : '');
  const riskKeyword = pc && pc.riskKeyword ? pc.riskKeyword
    : (run && run.riskKeyword ? run.riskKeyword
    : (run && run.riskHits && run.riskHits.length ? run.riskHits.join('、') : ''));
  const riskDetail = agentRiskDetailFrom(run || {}, pc || {});
  const impactDescription = pc && pc.impactDescription ? pc.impactDescription : '';

  return `
    <div class="confirm-card${isHighRisk ? ' confirm-card-high-risk' : ''}">
      <div class="confirm-card-head">
        <span class="confirm-card-icon">${meta.icon}</span>
        <span class="confirm-card-label">${escapeHtml(meta.label)}</span>
        ${isHighRisk ? '<span class="confirm-card-tag-risk">高风险</span>' : ''}
        ${createdAt ? `<span class="confirm-card-time">${escapeHtml(createdAt)}</span>` : ''}
      </div>
      ${pendingAction ? `<div class="confirm-action">Agent 想要：${escapeHtml(String(pendingAction).slice(0, 200))}</div>` : ''}
      ${riskKeyword ? `<div class="confirm-risk">风险原因：命中关键词 "${escapeHtml(riskKeyword)}"</div>` : ''}
      ${agentRiskDetailHtml(riskDetail)}
      ${impactDescription ? `<div class="confirm-impact">影响：${escapeHtml(String(impactDescription).slice(0, 200))}</div>` : ''}
      ${message ? `<div class="confirm-card-msg">${escapeHtml(message.slice(0, 240))}</div>` : ''}
      ${(type === 'case_retrieval_confirm' || type === 'case_match_uncertain') ? confirmCandidateListHtml(run, pc) : ''}
      <div class="confirm-card-actions">
        <button class="btn-sm" onclick="agentActiveTab='${viewTab}';showAgentWorkbench();">查看</button>
        <button class="btn-sm success" onclick="confirmAgentRunAction('${escapeHtml(okAction)}','${escapeHtml(pcId)}','${escapeHtml(type)}',${isHighRisk ? 'true' : 'false'})">${type === 'case_retrieval_confirm' || type === 'case_match_uncertain' ? '复用此用例继续' : (type === 'generated_yaml_draft' ? '确认草稿继续' : '确认执行')}</button>
        <button class="btn-sm" onclick="confirmAgentRunAction('${escapeHtml(skipAction)}','${escapeHtml(pcId)}','${escapeHtml(type)}',false)">${type === 'case_retrieval_confirm' || type === 'case_match_uncertain' ? '不复用，生成新 YAML' : '跳过'}</button>
        <button class="btn-sm danger" onclick="cancelAgentRun()">取消运行</button>
      </div>
    </div>
  `;
}

function confirmAgentRunAction(action, pcId, type, highRisk) {
  const isCaseReuse = type === 'case_retrieval_confirm' || type === 'case_match_uncertain';
  const extra = {};
  if (isCaseReuse) {
    extra.selectedCases = selectedConfirmCandidatePaths(pcId);
    if (action === 'CONFIRM_CASE_REUSE' && !extra.selectedCases.length) {
      showToast('请至少选择一条要回归的用例', 'warn');
      return;
    }
  }
  if (highRisk) {
    if (typeof openRiskConfirmModal === 'function') {
      openRiskConfirmModal({
        action: action,
        message: type ? `即将执行：${type}` : '请确认执行平台级高风险动作',
        onConfirm: () => {
          if (typeof confirmAgentRun === 'function') confirmAgentRun(action, pcId, extra);
        }
      });
      return;
    }
    const typed = window.prompt('此操作为高风险，请输入"确认"以继续：');
    if (typed !== '确认') return;
  }
  if (typeof confirmAgentRun === 'function') confirmAgentRun(action, pcId, extra);
}

// Round 5: 高风险二次确认 modal（必须输入"确认"才允许执行）
let riskConfirmCallback = null;

function openRiskConfirmModal(opts = {}) {
  const action = opts.action || '平台级高风险动作';
  const message = opts.message || '该操作可能会影响线上数据/真实环境，请仔细确认。';
  const keywords = Array.isArray(opts.keywords) && opts.keywords.length
    ? opts.keywords
    : (typeof agentRiskHits === 'function' ? agentRiskHits([action, message].join('\n')) : []);
  riskConfirmCallback = typeof opts.onConfirm === 'function' ? opts.onConfirm : null;
  const actionEl = document.getElementById('risk-modal-action');
  const messageEl = document.getElementById('risk-modal-message');
  const keywordsEl = document.getElementById('risk-modal-keywords');
  const input = document.getElementById('risk-modal-input');
  const okBtn = document.getElementById('risk-modal-confirm');
  if (actionEl) actionEl.textContent = action;
  if (messageEl) {
    let highlighted = escapeHtml(message);
    keywords.forEach(kw => {
      const re = new RegExp(escapeRegExp(String(kw)), 'g');
      highlighted = highlighted.replace(re, `<mark class="risk-keyword">${escapeHtml(String(kw))}</mark>`);
    });
    messageEl.innerHTML = highlighted;
  }
  if (keywordsEl) {
    keywordsEl.innerHTML = keywords.length
      ? '命中风险关键词：' + keywords.map(k => `<span class="risk-keyword-chip">${escapeHtml(String(k))}</span>`).join('')
      : '';
  }
  if (input) {
    input.value = '';
    input.oninput = () => {
      if (okBtn) okBtn.disabled = (input.value || '').trim() !== '确认';
    };
  }
  if (okBtn) okBtn.disabled = true;
  const overlay = document.getElementById('modal-risk-confirm');
  if (overlay) overlay.classList.add('show');
  setTimeout(() => input && input.focus(), 50);
}

function closeRiskConfirmModal(confirmed) {
  const overlay = document.getElementById('modal-risk-confirm');
  const input = document.getElementById('risk-modal-input');
  if (confirmed) {
    if (!input || (input.value || '').trim() !== '确认') {
      showToast('请先输入"确认"', 'error');
      return;
    }
  }
  if (overlay) overlay.classList.remove('show');
  const cb = riskConfirmCallback;
  riskConfirmCallback = null;
  if (confirmed && typeof cb === 'function') {
    try { cb(); } catch(e) { showToast('执行失败：' + (e.message || e), 'error'); }
  }
}

function escapeRegExp(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function agentFailureActionsHtml(run) {
  return `<p class="generate-hint">先查看失败诊断。修正目标或配置后可启动新任务；按原输入重试会创建新记录，旧记录和报告保留。修复草稿需先生成并人工确认，才会替换 YAML。</p>
    <div class="agent-actions" style="margin-top:8px;">
      <button class="btn-sm primary" type="button" onclick="setAgentTab('failure');document.getElementById('agent-artifacts-card')?.scrollIntoView({block:'start'})">查看失败诊断</button>
      <button class="btn-sm" type="button" onclick="retryAgentRunById(${jsArg(run.runId)})" ${canOperateAgent() ? '' : 'disabled'}>按原输入新建重试</button>
    </div>`;
}

function renderAgentCenter() {
  const title = document.getElementById('jobs-title');
  const count = document.getElementById('jobs-count');
  const list = document.getElementById('jobs-list');
  if (!title || !count || !list) return;
  title.textContent = 'Agent 状态';
  const run = currentAgentRun();
  const elapsedText = agentRunElapsedText(run);
  const progressPct = agentRunProgressPct(run);

  count.textContent = run ? `${agentModeText(run.mode)} · ${agentRunDisplayStatusText(run)}${agentRunIsTerminal(run) ? ' · 最近记录' : ''}` : '暂无 Agent 任务';

  if (!run) {
    const recentRuns = agentRuns.slice(0, 5);
    list.innerHTML = `
      <div class="agent-side">
        <div class="agent-side-card agent-onboarding-card">
          <div class="agent-side-title">从这里开始</div>
          <ol class="agent-onboarding-steps">
            <li><strong>1</strong><span>在左侧写清测试目标</span></li>
            <li><strong>2</strong><span>确认应用、业务和在线设备</span></li>
            <li><strong>3</strong><span>预览计划或直接启动 Agent</span></li>
          </ol>
          <div class="agent-side-actions">
            <button class="btn-sm primary" onclick="document.getElementById('agent-goal')?.focus()">填写测试目标</button>
            <button class="btn-sm" onclick="activateWorkflow('agent_history')">查看运行记录</button>
          </div>
        </div>
        ${recentRuns.length ? `
        <div class="agent-side-card">
          <div class="agent-side-title" style="font-size:14px;font-weight:600;">最近运行</div>
          <div class="agent-timeline">
            ${recentRuns.map(r => `
              <div class="agent-timeline-item ${r.status === 'DONE' ? 'success' : (r.status === 'CANCELLED' || r.status === 'FAILED' ? 'failed' : (r.status === 'WAIT_CONFIRM' ? 'waiting' : 'running'))}">
                <button class="btn-sm" type="button" onclick="openAgentRunTrace(${jsArg(r.runId)}, 'agent')">${escapeHtml((r.target || r.goal || r.runId || '未命名运行').slice(0, 60))}</button>
                <div>${escapeHtml(agentStatusText(r.status))} · ${escapeHtml(agentModeText(r.mode))}</div>
                <div style="font-size:11px;color:var(--text3);">${escapeHtml(agentRunDisplayTime(r).slice(0, 16))}</div>
              </div>
            `).join('')}
          </div>
        </div>
        ` : ''}
      </div>
    `;
    return;
  }

  const steps = run.steps || [];
  const confirmations = run.pendingConfirmations || [];
  const artifacts = run.artifacts || {};
  const failure = artifacts.failureAnalysis || run.error || '';

  // Build step timeline
  const stepLabels = AUTO_AGENT_STEP_LABELS;
  const visibleSteps = steps.filter(s => s.status !== 'PENDING' || s.step === run.currentStep);

  list.innerHTML = `
    <div class="agent-side">
      <!-- Block 1: 当前 Agent Run -->
      <div class="agent-side-card">
        <div class="agent-side-title" style="font-size:14px;font-weight:600;">${escapeHtml(agentRunPanelTitle(run))}</div>
        <div class="agent-kv">
          <strong>运行编号</strong><span style="font-family:var(--mono);font-size:12px;">${escapeHtml((run.runId || '').slice(0, 24))}</span>
          <strong>模式</strong><span>${escapeHtml(agentModeText(run.mode))}</span>
          <strong>${escapeHtml(agentRunStepFieldLabel(run))}</strong><span>${escapeHtml(agentStepLabel(run.currentStep))}</span>
          <strong>目标</strong><span>${escapeHtml((run.target || run.options?.goal || '').slice(0, 60))}</span>
          <strong>进度</strong><span>${progressPct}%</span>
          <strong>已耗时</strong><span>${elapsedText}</span>
          <strong>状态</strong><span class="status-pill ${escapeHtml(agentRunPillClass(run))}">${escapeHtml(agentRunDisplayStatusText(run))}</span>
          <strong>风险</strong><span>${escapeHtml(agentRiskText(run.riskLevel))}${run.riskHits?.length ? ' · ' + run.riskHits.join('、') : ''}</span>
        </div>
        <div style="margin-top:8px;height:6px;background:var(--surface3);border-radius:3px;overflow:hidden;">
          <div style="height:100%;width:${progressPct}%;background:${agentRunProgressColor(run)};border-radius:3px;transition:width 0.3s;"></div>
        </div>
      </div>

      ${agentInputSummaryHtml(run)}

      <!-- Block 2: 待我确认 -->
      ${confirmations.length > 0 || run.status === 'WAIT_CONFIRM' || run.status === 'WAIT_CONFIRM_RUN' || run.status === 'WAIT_CONFIRM_BUG' ? `
      <div class="agent-side-card agent-confirm">
        <div class="agent-side-title" style="font-size:14px;font-weight:600;color:var(--warn);">
          待我确认 <span class="confirm-badge">${confirmations.length || 1}</span>
        </div>
        ${confirmations.map(pc => renderConfirmCard(run, pc)).join('')}
        ${!confirmations.length && (run.status === 'WAIT_CONFIRM' || run.status === 'WAIT_CONFIRM_RUN') ? renderConfirmCard(run, {
          id: '',
          type: 'confirm_before_run',
          message: 'Agent 等待人工确认，请检查产物后决定是否继续。',
          createdAt: run.updatedAt
        }) : ''}
        ${!confirmations.length && run.status === 'WAIT_CONFIRM_BUG' ? renderConfirmCard(run, {
          id: '',
          type: 'bug_draft',
          message: 'Agent 已生成缺陷草稿，是否提交飞书？',
          createdAt: run.updatedAt
        }) : ''}
      </div>
      ` : ''}

      ${run.status === 'FAILED' ? `
      <div class="agent-side-card">
        <div class="agent-side-title" style="color:var(--danger);">失败处理</div>
        <div class="agent-kv">
          <strong>失败原因</strong><span>${escapeHtml(agentFailureDisplayText(failure))}</span>
        </div>
        ${agentDiagnosisHtml(run)}
        ${agentFailureActionsHtml(run)}
      </div>
      ` : ''}

      <!-- Block 3: 本次产物 -->
      <div class="agent-side-card">
        <div class="agent-side-title" style="font-size:14px;font-weight:600;">本次产物</div>
        <div class="artifacts-section">
          ${(() => {
            const mc = artifacts.matchedCases || artifacts.cases;
            const mcText = mc ? `${Array.isArray(mc) ? mc.length : 1}个` : (artifacts.matchedCount ? `${artifacts.matchedCount}个` : '');
            return renderArtifactItem('匹配用例', mcText, mc || artifacts.matchedCount, 'cases');
          })()}
          ${renderArtifactItem('质量检查', artifacts.qualityReport ? (artifacts.qualityReport.statusText || '已生成') : '', artifacts.qualityReport, 'quality')}
          ${(() => {
            const rows = typeof agentYamlDisplayRows === 'function' ? agentYamlDisplayRows(artifacts) : [];
            const data = rows.length
              ? rows
              : (artifacts.generatedYaml || artifacts.yamlDraft || artifacts.generatedYamlPaths || artifacts.generatedYamlPath || '');
            return renderArtifactItem('生成YAML', rows.length ? `${rows.length} 份` : (data ? '已生成' : ''), data, 'yaml');
          })()}
          ${renderArtifactItem('同步至 Sonic 平台', artifacts.sonicSync ? (agentToolStatusText(artifacts.sonicSync.status) || '已完成') : '', artifacts.sonicSync, 'sonic')}
          ${(() => {
            const progress = artifacts.rerunProgress || artifacts.jobProgress || {};
            const created = progress.createdCount || artifacts.rerunResult?.createdCount || 0;
            const total = progress.sourceFailedCount || progress.total || artifacts.jobResult?.failedCount || 0;
            const text = created ? `重跑 ${created}/${total || created}` : (artifacts.jobId || artifacts.sonicJob || (progress.total ? `${progress.total} 个任务` : ''));
            return renderArtifactItem('执行任务', text, progress.total || created || artifacts.jobId || artifacts.sonicJob, 'execution');
          })()}
          ${renderArtifactItem('报告', artifacts.reportId || (artifacts.report ? '已生成' : '') || '', '', artifacts.reportId || artifacts.report, 'report')}
          ${renderArtifactItem('失败分析', artifacts.failureAnalysis ? failureTypeText(artifacts.failureAnalysis.failureType || '已分析') : '', artifacts.failureAnalysis, 'failure')}
          ${(() => {
            const summary = artifacts.repairSummary || {};
            const countText = summary.draftCount
              ? `${summary.draftCount} 条 / 失败 ${summary.failedTaskCount || summary.repairTargetCount || summary.draftCount}`
              : (artifacts.repairDraftId || (artifacts.repairDraft ? '已生成' : '') || '');
            return renderArtifactItem('修复草稿', countText, summary.draftCount || artifacts.repairDraftId || artifacts.repairDraft, 'repair');
          })()}
          ${renderArtifactItem('缺陷草稿', artifacts.bugDraftId || (artifacts.bugDraft ? '已生成' : '') || '', '', artifacts.bugDraftId || artifacts.bugDraft, 'bug')}
          ${renderArtifactItem('总结', artifacts.summary ? '已生成' : '', artifacts.summary, 'summary')}
        </div>
      </div>

      <!-- Block 4: 运行轨迹 -->
      <div class="agent-side-card">
        <div class="agent-side-title" style="font-size:14px;font-weight:600;">运行轨迹</div>
        <div class="agent-timeline">
          ${visibleSteps.length ? visibleSteps.map(step => {
            const stepStatus = step.status || 'PENDING';
            const cls = stepStatus === 'SUCCESS' ? 'success' : (stepStatus === 'FAILED' ? 'failed' : (stepStatus === 'WAIT_CONFIRM' ? 'waiting' : 'running'));
            const icon = cls === 'success' ? '✓' : (cls === 'failed' ? '✗' : (cls === 'waiting' ? '⏸' : '●'));
            return `
              <div class="agent-timeline-item ${cls}">
                <strong>${icon} ${escapeHtml(agentStepLabel(step.step))}</strong>
                <div>${escapeHtml(step.summary || '')}</div>
                <div style="font-size:11px;color:var(--text3);">${step.startedAt ? escapeHtml(step.startedAt.replace('T',' ').slice(11,19)) : ''}${step.endedAt && step.startedAt ? ' · ' + Math.round((Date.parse(step.endedAt)-Date.parse(step.startedAt))/1000) + 's' : ''}</div>
              </div>
            `;
          }).join('') : '<div class="job-empty">等待 Agent开始执行</div>'}
        </div>
      </div>

      <!-- Block 5: 最近运行 -->
      <div class="agent-side-card">
        <div class="agent-side-title" style="font-size:14px;font-weight:600;">最近运行</div>
        <div class="agent-timeline">
          ${agentRuns.slice(0, 10).map(r => {
            const input = agentInputSummaryFromRun(r);
            const title = input.target || r.target || r.options?.goal || r.runId || '未命名任务';
            return `
            <div class="agent-timeline-item ${r.status === 'DONE' ? 'success' : (r.status === 'CANCELLED' || r.status === 'FAILED' ? 'failed' : (r.status === 'WAIT_CONFIRM' ? 'waiting' : 'running'))}">
              <strong>${escapeHtml(String(title).slice(0, 36))}</strong>
              <div>${escapeHtml(agentStatusText(r.status))} · ${escapeHtml(agentStepLabel(r.currentStep))}</div>
              <div class="agent-timeline-input">${escapeHtml(input.compactLine || input.badges?.slice(0, 3).join('；') || '')}</div>
              <div style="font-size:11px;color:var(--text3);">${escapeHtml(agentRunDisplayTime(r).slice(0, 16))}</div>
            </div>
          `}).join('') || `${renderEmptyState('agent_history')}`}
        </div>
      </div>
    </div>
  `;
}

function knowledgeManagerHtml(returnWorkflow = '') {
  return `
    <div class="knowledge-manager">
      <div class="knowledge-manager-head">
        <div class="knowledge-manager-title">
          <h2>页面知识库</h2>
          <p>按应用、模块、链路和测试/基线库维护页面资产。生成和修复会按 APP 包名隔离引用。</p>
        </div>
        <div class="knowledge-manager-actions">
          ${returnWorkflow === 'generate' ? '<button class="btn-sm" onclick="activateWorkflow(\'generate\')">返回 AI 生成</button>' : ''}
          <button class="btn-sm" onclick="refreshKnowledgeManager()">刷新</button>
          <button class="btn-sm success" onclick="openKnowledgeQuickCreate()">新建页面知识</button>
          <button class="btn-sm primary" onclick="openKnowledgeFigmaImport()">导入 Figma</button>
        </div>
      </div>
      <div class="knowledge-manager-filters">
        <select id="km-app" onchange="handleKnowledgeManagerAppChange()"></select>
        <select id="km-module" onchange="syncKnowledgeManagerAppFromModule(); refreshKnowledgeManagerPages()"></select>
        <select id="km-tier" onchange="refreshKnowledgeManagerPages()">
          <option value="all">全部知识</option>
          <option value="test">测试库</option>
          <option value="baseline">基线库</option>
        </select>
        <input id="km-search" type="text" placeholder="搜索页面名 / 到达路径 / 关键元素" oninput="renderKnowledgeManagerCards()">
      </div>
      <div class="knowledge-manager-list" id="km-list">
        <div class="generate-knowledge-empty">正在加载页面知识...</div>
      </div>
    </div>
  `;
}

function preflightStatusText(status, ok) {
  if (status === 'error') return '异常';
  if (status === 'warn') return '待处理';
  return ok ? '正常' : '待处理';
}

function preflightActionHtml(item = {}) {
  if (item.key !== 'legacy' || item.ok) return '';
  return `<div class="preflight-card-actions">
    <button class="btn-sm primary" onclick="scanLegacySonicCases('all')">扫描旧/重复步骤</button>
    <small>先展示全部待处理项；清理时仍需人工确认，不会直接删除。</small>
  </div>`;
}

function preflightDashboardHtml() {
  return `
    <div class="preflight-dashboard">
      <div class="preflight-head">
        <div class="preflight-title">
          <h2>环境体检工作台</h2>
          <p>先体检，再生成、同步和执行。这里会把 Sonic、Runner、模型和旧/重复步骤清理状态集中展示。</p>
        </div>
        <div class="preflight-actions">
          <button class="btn-sm" onclick="loadPreflightDashboard(false)">快速体检</button>
          <button class="btn-sm primary" onclick="loadPreflightDashboard(true)">深度体检</button>
          <button class="btn-sm success" onclick="showGenerateYaml()">开始生成</button>
        </div>
      </div>
      <div class="preflight-next" id="preflight-next">正在加载体检结果...</div>
      <div class="preflight-grid" id="preflight-grid">
        <div class="job-empty">正在体检...</div>
      </div>
    </div>
  `;
}

async function showPreflightDashboard(live=false) {
  if (!(await saveEditorBeforeNavigation('已进入环境体检工作台'))) return;
  resetYamlToolbarForManager();
  if (activeWorkflow !== 'system_config') {
    setActiveWorkflow('system_config');
  }
  document.getElementById('toolbar-path').innerHTML = '<span>📁</span> 环境体检';
  document.getElementById('toolbar-help').textContent = '按体检结果处理异常，全部关键项正常后再同步至 Sonic 平台。';
  document.getElementById('file-info').textContent = '环境体检';
  const area = document.getElementById('editor-area');
  area.className = 'editor-area';
  area.innerHTML = preflightDashboardHtml();
  await loadPreflightDashboard(live);
}

function renderPreflightDashboard(data, options = {}) {
  const grid = document.getElementById('preflight-grid');
  const next = document.getElementById('preflight-next');
  if (!grid || !next) return;
  const checks = data.checks || [];
  const criticalBad = checks.filter(item => ['task_service', 'dashscope', 'sonic', 'bridge'].includes(item.key) && !item.ok);
  const warn = checks.filter(item => item.status === 'warn' || (!item.ok && !criticalBad.includes(item)));
  if (criticalBad.length) {
    next.textContent = `下一步：先处理 ${criticalBad.map(item => item.title).join('、')}，否则同步和 Sonic 执行会不稳定。`;
  } else if (warn.length) {
    next.textContent = `下一步：核心链路可用，但建议处理 ${warn.map(item => item.title).join('、')}。`;
  } else if (options.deep) {
    next.textContent = '下一步：环境正常，可以上传需求新建自动化测试，或把已入库/基线用例同步至 Sonic 平台。';
  } else {
    next.textContent = '下一步：基础检查正常；快速体检未扫描旧/重复 Sonic 脚本。同步或执行 Sonic 前，请再运行深度体检。';
  }
  grid.innerHTML = checks.map(item => `
    <div class="preflight-card ${escapeHtml(item.status || (item.ok ? 'normal' : 'warn'))}">
      <div class="preflight-card-title">
        <span>${escapeHtml(item.title)}</span>
        <span class="preflight-badge ${escapeHtml(item.status || (item.ok ? 'normal' : 'warn'))}">${escapeHtml(preflightStatusText(item.status, item.ok))}</span>
      </div>
      <div class="preflight-detail">${escapeHtml(item.detail || '-')}</div>
      ${item.action && !item.ok ? `<div class="preflight-detail">建议：${escapeHtml(item.action)}</div>` : ''}
      ${preflightActionHtml(item)}
    </div>
  `).join('');
}

async function loadPreflightDashboard(live=false) {
  const grid = document.getElementById('preflight-grid');
  const next = document.getElementById('preflight-next');
  if (grid) grid.innerHTML = '<div class="job-empty">正在体检...</div>';
  if (next) next.textContent = live ? '正在深度体检，包含 Sonic 旧/重复步骤扫描...' : '正在快速体检...';
  try {
    const data = await apiRequest(`/preflight/dashboard${live ? '?live=1' : ''}`);
    renderPreflightDashboard(data, {deep: live});
    const checks = Array.isArray(data.checks) ? data.checks : [];
    const pendingCount = checks.filter(item => item.status === 'warn' || !item.ok).length;
    if (!data.ok) showToast('环境体检发现阻断项', 'error');
    else if (pendingCount) showToast(`核心链路可用，但有 ${pendingCount} 项待处理`, 'warn');
    else showToast(live ? '✓ 环境体检通过' : '✓ 基础检查通过；深度维护项尚未扫描', 'success');
  } catch(e) {
    if (next) next.textContent = e.message || '体检失败';
    if (grid) grid.innerHTML = '';
    showToast(e.message || '环境体检失败', 'error');
  }
}

function normalizeWorkflowKey(sectionKey) {
  return sectionKey === 'repair' ? 'failure_analysis' : sectionKey;
}

function setActiveWorkflow(sectionKey, options = {}) {
  clearManagementSearchTimers();
  const normalizedKey = normalizeWorkflowKey(sectionKey);
  if (activeWorkflow==='mobile_tracking' && normalizedKey!==activeWorkflow) window.MobileTrackingPage?.leave();
  if (normalizedKey==='mobile_tracking' || activeWorkflow==='mobile_tracking') {
    const url=new URL(location.href);
    if(normalizedKey==='mobile_tracking')url.searchParams.set('view','tracking');
    else if(url.searchParams.get('view')==='tracking')url.searchParams.delete('view');
    history.replaceState(history.state,'',url);
  }
  if (typeof isUiSimpleWorkflow === 'function' && (isUiSimpleWorkflow(activeWorkflow) || activeWorkflow === 'ai_practice') && typeof leaveUiSimpleWorkflow === 'function') leaveUiSimpleWorkflow({discardReportIntent: normalizedKey !== activeWorkflow});
  if (activeWorkflow === 'operation_history' && normalizedKey !== 'operation_history' && typeof leaveOperationHistory === 'function') leaveOperationHistory();
  activeWorkflow = WORKFLOW_SECTIONS[normalizedKey] ? normalizedKey : 'dashboard';
  sessionStorage.setItem('midscene_active_workflow', activeWorkflow);
  resetWorkflowScrollPosition();
  updateWorkbenchPanelMode();
  renderWorkflowNav();
  if (typeof applyAccessNavigation === 'function') applyAccessNavigation();
  const section = WORKFLOW_SECTIONS[activeWorkflow];
  const help = document.getElementById('toolbar-help');
  if (help) help.textContent = section.help;
  updateContextToolbar();
  if (options.renderGuide && !hasOpenEditor()) showWorkflowGuide(activeWorkflow);
}

function clearManagementSearchTimers() {
  if (agentHistoryFilterTimer) clearTimeout(agentHistoryFilterTimer);
  if (reportFilterTimer) clearTimeout(reportFilterTimer);
  if (repairJobFilterTimer) clearTimeout(repairJobFilterTimer);
  if (feishuDraftFilterTimer) clearTimeout(feishuDraftFilterTimer);
  agentHistoryFilterTimer = null;
  reportFilterTimer = null;
  repairJobFilterTimer = null;
  feishuDraftFilterTimer = null;
}

function resetWorkflowScrollPosition() {
  const reset = () => {
    window.scrollTo(0, 0);
    const area = document.getElementById('editor-area');
    if (area) area.scrollTop = 0;
    area?.querySelectorAll('.review-page, .workflow-guide, .agent-workbench, .module-directory').forEach(node => {
      node.scrollTop = 0;
    });
  };
  reset();
  requestAnimationFrame(reset);
}

function restoreWorkflowPreference() {
  const saved = normalizeWorkflowKey(sessionStorage.getItem('midscene_active_workflow') || '');
  activeWorkflow = WORKFLOW_SECTIONS[saved] ? saved : 'ai_practice';
  return activeWorkflow;
}

function initNavigationGroupPreferences() {
  const densityKey = 'midscene_nav_density_v2';
  const needsCompactMigration = localStorage.getItem(densityKey) !== 'done';
  const activeButton = document.querySelector(`.workflow-step[data-workflow="${activeWorkflow}"]`);
  const activeGroup = activeButton?.closest('.nav-group')?.dataset.navGroup || 'agent';
  document.querySelectorAll('.nav-group[data-nav-group]').forEach(group => {
    if (group.dataset.preferenceReady === '1') return;
    const key = `midscene_nav_group_${group.dataset.navGroup}`;
    const stored = localStorage.getItem(key);
    if (needsCompactMigration) {
      group.open = group.dataset.navGroup === activeGroup;
      localStorage.setItem(key, group.open ? 'open' : 'closed');
    } else if (stored !== null) {
      group.open = stored === 'open';
    }
    group.addEventListener('toggle', () => localStorage.setItem(key, group.open ? 'open' : 'closed'));
    group.dataset.preferenceReady = '1';
  });
  if (needsCompactMigration) localStorage.setItem(densityKey, 'done');
}

function setWorkflowBadge(id, value) {
  const badge = document.getElementById(id);
  if (!badge) return;
  const count = Math.max(0, Number(value) || 0);
  badge.textContent = count > 99 ? '99+' : String(count);
  badge.hidden = count === 0;
}

function updateNavigationBadges() {
  const runs = Array.isArray(agentRuns) ? agentRuns : [];
  const pendingConfirmations = runs.filter(run => {
    const confirmations = run.pendingConfirmations || run.confirmations || [];
    return confirmations.length || /^WAIT_CONFIRM/.test(String(run.status || ''));
  }).length;
  const failedJobs = (Array.isArray(latestJobs) ? latestJobs : []).filter(job => ['failed', 'timeout', 'error'].includes(String(job.status || '').toLowerCase())).length;
  const pendingDrafts = (Array.isArray(feishuDrafts) ? feishuDrafts : []).filter(draft => String(draft.status || '').toUpperCase() === 'DRAFT').length;
  setWorkflowBadge('workflow-badge-history', runs.length);
  setWorkflowBadge('workflow-badge-confirm', pendingConfirmations);
  setWorkflowBadge('workflow-badge-reports', failedJobs);
  setWorkflowBadge('workflow-badge-drafts', pendingDrafts);
}

function renderActiveWorkflowPage(options = {}) {
  if (typeof isUiSimpleWorkflow === 'function' && isUiSimpleWorkflow(activeWorkflow)) return showUiSimpleWorkflow();
  if (activeWorkflow === 'mobile_tracking') return window.MobileTrackingPage.mount();
  if (activeWorkflow === 'ai_billing') { showBillingPage(); return true; }
  if (activeWorkflow === 'ai_practice') return showAiPractice();
  if (activeWorkflow === 'operation_history') return showOperationHistory(options) || true;
  if (activeWorkflow === 'identity') return showIdentityManagement() || true;
  if (activeWorkflow === 'dashboard' || activeWorkflow === 'agent') {
    showAgentWorkbench();
    return true;
  }
  if (activeWorkflow === 'agent_history') {
    renderAgentHistoryPage(options);
    return true;
  }
  if (activeWorkflow === 'agent_confirm') {
    renderAgentConfirmPage({ refresh: false, ...(options || {}) });
    return true;
  }
  if (activeWorkflow === 'reports' && typeof showReportsCenter === 'function') return showReportsCenter() || true;
  if (activeWorkflow === 'failure_analysis' && typeof showAiRepairCenter === 'function') return showAiRepairCenter() || true;
  if (activeWorkflow === 'bug_drafts') return showBugDraftCenter({ refresh: false }) || true;
  if (activeWorkflow === 'config') return showModelConfigCenter() || true;
  if (activeWorkflow === 'app_config') return showAppConfigCenter() || true;
  if (activeWorkflow === 'feishu_config') return showFeishuConfigCenter() || true;
  if (activeWorkflow === 'sonic_config') return showSonicConfigCenter() || true;
  if (activeWorkflow === 'system_config') return showPreflightDashboard() || true;
  if (activeWorkflow === 'device_recorder' && typeof showDeviceRecorder === 'function') return showDeviceRecorder() || true;
  showWorkflowGuide(activeWorkflow);
  return false;
}

function updateWorkbenchPanelMode() {
  const workbench = document.querySelector('.workbench');
  if (!workbench) return;
  const rightPanelWorkflows = new Set([
    'dashboard',
    'agent',
    'execute'
  ]);
  workbench.classList.toggle('hide-jobs', !rightPanelWorkflows.has(activeWorkflow));
}

// 上下文工具栏：根据当前模块动态展示标题/按钮
const CONTEXT_TOOLBAR_MAP = {
  mobile_tracking: { module:'ui', icon:'', title:'埋点测试', refreshLabel:'刷新报告与设备', refreshFn:'void 0' },
  ai_practice: { module: 'settings', icon: '', title: 'AI 测试实战', refreshLabel: '在页面内刷新探针', refreshFn: 'void 0' },
  ui_start: { module: 'ui', icon: '', title: '开始测试', refreshLabel: '刷新状态', refreshFn: 'refreshUiSimpleWorkflow()' },
  ui_monkey: { module: 'ui', icon: '', title: 'Monkey 稳定性测试', refreshLabel: '刷新任务', refreshFn: 'uiMonkeyPage?.refresh()' },
  ui_builds: { module: 'ui', icon: '', title: '发包验收', refreshLabel: '刷新构建', refreshFn: 'uiBuildPage?.refresh()' },
  ui_schedules: { module: 'ui', icon: '', title: '定时任务', refreshLabel: '刷新定时任务', refreshFn: 'uiSchedulePage?.refresh()' },
  ui_library: { module: 'ui', icon: '', title: '用例库', refreshLabel: '刷新状态', refreshFn: 'refreshUiSimpleWorkflow()' },
  ui_reports: { module: 'ui', icon: '', title: '我的报告', refreshLabel: '刷新状态', refreshFn: 'refreshUiSimpleWorkflow()' },
  operation_history: { module: 'settings', icon: '', title: '业务操作记录', refreshLabel: '刷新记录', refreshFn: 'showOperationHistory()' },
  identity: { module: 'settings', icon: '', title: '成员与权限', refreshLabel: '刷新', refreshFn: 'showIdentityManagement()' },
  account: { module: 'settings', icon: '', title: '个人账号', refreshLabel: '个人资料与会话', refreshFn: 'showPersonalAccount()' },
  // Agent模块
  dashboard:        { module: 'agent',    icon: '⌂', title: 'Agent 控制', refreshLabel: '刷新状态', refreshFn: 'loadJobs(true)' },
  agent_history:    { module: 'agent',    icon: '⌂', title: 'Agent 控制', refreshLabel: '刷新状态', refreshFn: 'loadAgentRunsHistory()' },
  agent_confirm:    { module: 'agent',    icon: '⌂', title: 'Agent 控制', refreshLabel: '刷新状态', refreshFn: 'renderAgentConfirmPage()' },
  // 用例 模块
  assets:           { module: 'cases',    icon: '📁', title: '用例操作', refreshLabel: '刷新用例', refreshFn: 'loadModules({force:true})' },
  generate:         { module: 'cases',    icon: '✦', title: '用例操作', refreshLabel: '刷新用例', refreshFn: 'loadModules({force:true})' },
  yaml_edit:        { module: 'cases',    icon: '✎', title: '用例操作', refreshLabel: '刷新用例', refreshFn: 'loadModules({force:true})' },
  // 执行 模块
  execute:          { module: 'run',      icon: '▶', title: '执行操作', refreshLabel: '刷新任务', refreshFn: 'loadJobs(true)' },
  baseline:         { module: 'run',      icon: '⇄', title: '执行操作', refreshLabel: '刷新任务', refreshFn: 'loadJobs(true)' },
  repair:           { module: 'run',      icon: '🔁', title: '执行操作', refreshLabel: '刷新任务', refreshFn: 'loadJobs(true)' },
  // 报告 模块
  reports:          { module: 'report',   icon: '📊', title: '报告', refreshLabel: '刷新报告', refreshFn: 'loadJobs(true).then(()=>showReportsCenter())' },
  failure_analysis: { module: 'report',   icon: '🔍', title: '报告', refreshLabel: '刷新任务', refreshFn: 'loadJobs(true).then(()=>showAiRepairCenter())' },
  bug_drafts:       { module: 'report',   icon: '📝', title: '报告', refreshLabel: '刷新草稿', refreshFn: 'showBugDraftCenter({refresh:true})' },
  // 配置 模块
  config:           { module: 'settings', icon: '⚙', title: '配置', refreshLabel: '刷新配置', refreshFn: 'showModelConfigCenter()' },
  app_config:       { module: 'settings', icon: '⚙', title: '配置', refreshLabel: '刷新配置', refreshFn: 'showAppConfigCenter()' },
  sonic_config:     { module: 'settings', icon: '⚙', title: '配置', refreshLabel: '刷新状态', refreshFn: 'refreshSonicRunnerDevices()' },
  feishu_config:    { module: 'settings', icon: '⚙', title: '配置', refreshLabel: '刷新配置', refreshFn: 'showFeishuConfigCenter()' },
  system_config:    { module: 'settings', icon: '⚙', title: '配置', refreshLabel: '刷新配置', refreshFn: 'showPreflightDashboard()' }
};

function updateContextToolbar() {
  const ctx = CONTEXT_TOOLBAR_MAP[activeWorkflow] || CONTEXT_TOOLBAR_MAP.dashboard;
  const section = WORKFLOW_SECTIONS[activeWorkflow] || WORKFLOW_SECTIONS.dashboard;
  // 文件被打开时，path 由 openFile 接管，这里不覆盖
  if (!currentFile) {
    const path = document.getElementById('toolbar-path');
    if (path) {
      path.innerHTML = `<span id="toolbar-context-icon">${ctx.icon}</span> <span id="toolbar-context-title">${section.title}</span>`;
    }
  }
  const label = document.getElementById('context-action-label');
  if (label) label.textContent = ctx.title;
  const refreshBtn = document.getElementById('context-action-refresh');
  if (refreshBtn) {
    refreshBtn.textContent = ctx.refreshLabel;
    refreshBtn.dataset.fn = ctx.refreshFn || '';
  }
  const addYamlBtn = document.getElementById('context-action-add-yaml');
  if (addYamlBtn) addYamlBtn.style.display = ctx.showAddYaml ? 'flex' : 'none';
}

function refreshActiveWorkflow() {
  if(activeWorkflow==='mobile_tracking'){document.querySelector('[data-tracking-workspace]')?.dispatchEvent(new Event('tracking-refresh'));return;}
  const ctx = CONTEXT_TOOLBAR_MAP[activeWorkflow] || CONTEXT_TOOLBAR_MAP.dashboard;
  const fn = ctx.refreshFn || 'loadJobs(true)';
  try {
    // eslint-disable-next-line no-new-func
    new Function(fn)();
  } catch(e) {
    showToast('刷新失败：' + (e.message || e), 'error');
  }
}

async function activateWorkflow(sectionKey) {
  const navigationId = activateWorkflow.navigationId = (activateWorkflow.navigationId || 0) + 1;
  const targetWorkflow = normalizeWorkflowKey(sectionKey);
  if (!canAccessWorkflow(targetWorkflow)) {
    showToast(targetWorkflow === 'generate' ? uiAiAccessReason() : ['dashboard', 'agent', 'agent_confirm'].includes(targetWorkflow) ? agentAccessReason() : `缺少 ${WORKFLOW_PERMISSIONS[targetWorkflow]} 权限，请联系管理员。`, 'error');
    return;
  }
  const section = WORKFLOW_SECTIONS[targetWorkflow] || WORKFLOW_SECTIONS.dashboard;
  if (typeof confirmUiCaseDraftLeave === 'function' && !confirmUiCaseDraftLeave()) return;
  const sourceWorkflow = activeWorkflow;
  const sourceIdentity = typeof uiSimpleIdentity === 'function' ? uiSimpleIdentity() : null;
  const sourcePage = document.querySelector('#editor-area .ui-simple-page');
  if (!(await saveEditorBeforeNavigation(`已进入「${section.title}」流程页`))) return;
  if (activateWorkflow.navigationId !== navigationId || activeWorkflow !== sourceWorkflow
      || (typeof uiSimpleIdentity === 'function' && uiSimpleIdentity() !== sourceIdentity)
      || (sourcePage && !sourcePage.isConnected)) return;
  if (typeof captureAgentFormDraft === 'function') captureAgentFormDraft();
  const keepFileContext = Boolean(currentFile && hasOpenEditor()
    && ['yaml_edit', 'execute', 'baseline', 'repair'].includes(targetWorkflow));
  closeTransientUiForNavigation();
  activeWorkspaceMode = '';
  setActiveWorkflow(targetWorkflow);
  if (!keepFileContext) resetYamlToolbarForManager();
  // 用例相关页面显示操作入口，其他页面隐藏
  const assetsHeader = document.getElementById('sidebar-header-assets');
  if (assetsHeader) assetsHeader.style.display = ['assets', 'generate', 'yaml_edit'].includes(activeWorkflow) ? '' : 'none';
  // round 4: 切换页面前，按目标页面动态决定数据加载与轮询
  applyLazyLoadForSection(activeWorkflow);
  if (typeof isUiSimpleWorkflow === 'function' && isUiSimpleWorkflow(activeWorkflow)) { showUiSimpleWorkflow(); return; }
  if (activeWorkflow === 'mobile_tracking') { window.MobileTrackingPage.mount(); return; }
  if (activeWorkflow === 'ai_billing') { showBillingPage(); return; }
  if (activeWorkflow === 'ai_practice') { showAiPractice(); return; }
  if (keepFileContext) {
    document.getElementById('toolbar-help').textContent = '当前 YAML 已保留；编辑后先保存，再选择单条调试或整文件执行。';
    updateWorkflowActionGroups();
    updateToolbarState();
    return;
  }
  if (activeWorkflow === 'operation_history') {
    showOperationHistory();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'identity') {
    showIdentityManagement();
    toggleLibrary(false);
    return;
  }
  // Handle config sub-pages
  if (activeWorkflow === 'config') {
    showModelConfigCenter();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'app_config') {
    showAppConfigCenter();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'sonic_config') {
    showSonicConfigCenter();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'feishu_config') {
    showFeishuConfigCenter();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'system_config') {
    showPreflightDashboard();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'device_recorder') {
    await showDeviceRecorder();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'knowledge') {
    showKnowledgeManager();
    toggleLibrary(false);
    return;
  }
  // Agent sub-pages
  if (activeWorkflow === 'agent_history') {
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'agent_confirm') {
    await renderAgentConfirmPage();
    toggleLibrary(false);
    return;
  }
  // Report sub-pages
  if (activeWorkflow === 'reports') {
    if (typeof showReportsCenter === 'function') showReportsCenter();
    else showWorkflowGuide('reports');
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'failure_analysis') {
    showAiRepairCenter();
    toggleLibrary(false);
    return;
  }
  if (activeWorkflow === 'bug_drafts') {
    await showBugDraftCenter({ refresh: true });
    toggleLibrary(false);
    return;
  }
  // YAML edit - show library + workflow guide
  if (activeWorkflow === 'yaml_edit') {
    showWorkflowGuide('yaml_edit');
    toggleLibrary(true);
    return;
  }
  // Toggle module-list visibility based on workflow
  const showLibrary = ['generate', 'execute', 'assets'].includes(activeWorkflow);
  toggleLibrary(showLibrary);
  document.getElementById('toolbar-path').innerHTML = `<span>📁</span> ${escapeHtml(section.title)}`;
  document.getElementById('toolbar-help').textContent = section.help;
  document.getElementById('file-info').textContent = section.title;
  if (activeWorkflow === 'execute' && !hasOpenEditor() && typeof showExecutionCenter === 'function') {
    showExecutionCenter();
    return;
  }
  if (activeWorkflow === 'assets' && !hasOpenEditor() && typeof showAssetsCenter === 'function') {
    showAssetsCenter();
    return;
  }
  if (activeWorkflow === 'dashboard') {
    showAgentWorkbench();
    return;
  }
  showWorkflowGuide(activeWorkflow);
}

// round 4: 集中处理“进入页面才拉数据 + 离开页面停轮询”
function applyLazyLoadForSection(sectionKey) {
  const NEEDS_MODULES = new Set([
    'assets', 'generate', 'device_recorder', 'execute', 'baseline', 'repair', 'yaml_edit', 'app_config', 'feishu_config', 'sonic_config'
  ]);
  const NEEDS_JOBS_POLLING = new Set([
    'execute', 'baseline', 'repair'
  ]);
  const NEEDS_JOBS = new Set([
    'reports', 'failure_analysis', 'execute', 'baseline', 'repair'
  ]);
  const NEEDS_RUNNERS = new Set([
    'execute', 'generate', 'baseline', 'repair', 'sonic_config'
  ]);

  if (sectionKey === 'agent_history' && typeof loadAgentRunsHistory === 'function') {
    loadAgentRunsHistory();
  }

  if (NEEDS_MODULES.has(sectionKey) && typeof ensureModulesLoaded === 'function') {
    ensureModulesLoaded().then(() => {
      if (sectionKey === 'execute' && activeWorkflow === 'execute' && !hasOpenEditor() && typeof showExecutionCenter === 'function') {
        showExecutionCenter();
      }
      if (sectionKey === 'assets' && activeWorkflow === 'assets' && !hasOpenEditor() && typeof showAssetsCenter === 'function') {
        showAssetsCenter();
      }
      if (activeWorkflow === 'app_config') showAppConfigCenter();
      if (activeWorkflow === 'feishu_config') showFeishuConfigCenter();
      if (activeWorkflow === 'sonic_config') showSonicConfigCenter();
    }).catch(() => {});
  }

  if (sectionKey === 'sonic_config') {
    refreshSonicRunnerDevices();
  } else if (NEEDS_RUNNERS.has(sectionKey) && typeof ensureRunnersLoaded === 'function') {
    ensureRunnersLoaded().then(() => {
      if (sectionKey === 'execute' && activeWorkflow === 'execute' && !hasOpenEditor() && typeof showExecutionCenter === 'function') {
        showExecutionCenter();
      }
    }).catch(() => {});
  }

  if (NEEDS_JOBS.has(sectionKey) && typeof ensureJobsLoaded === 'function') {
    const requiresFullJobHistory = ['reports', 'failure_analysis'].includes(sectionKey);
    ensureJobsLoaded(requiresFullJobHistory ? {force: true} : undefined).then(() => {
      if (sectionKey === 'reports' && activeWorkflow === 'reports' && typeof showReportsCenter === 'function') showReportsCenter();
      if (sectionKey === 'failure_analysis' && activeWorkflow === 'failure_analysis' && typeof showAiRepairCenter === 'function') showAiRepairCenter();
    }).catch(() => {});
  }

  if (NEEDS_JOBS_POLLING.has(sectionKey)) {
    if (typeof ensureJobsLoaded === 'function') {
      ensureJobsLoaded().catch(() => {});
    }
    if (typeof startJobsAutoRefresh === 'function' && !AppState.polling.jobs) {
      startJobsAutoRefresh();
    }
  } else if (typeof stopJobsAutoRefresh === 'function') {
    // 离开执行/报告类页面时停止 jobs 轮询，避免无谓后台请求
    stopJobsAutoRefresh();
  }

  // Agent 类页面进入时只补一次最近 10 条 runs
  const isAgentSection = ['dashboard', 'agent'].includes(sectionKey);
  if (isAgentSection && typeof ensureAgentRunsLoaded === 'function') {
    ensureAgentRunsLoaded({ limit: 10 }).then(() => {
      // 加载完成后，如果有活跃 run 且轮询未启动，自动恢复轮询
      if (typeof maybeAdjustAgentPolling === 'function') maybeAdjustAgentPolling(sectionKey);
    }).catch(() => {});
  }

  // 模型配置只在“配置→模型配置”按需加载
  if (sectionKey === 'config' && typeof ensureModelConfigLoaded === 'function') {
    ensureModelConfigLoaded().catch(() => {});
  }

  // 离开 Agent 页且 run 已结束时停止 Agent 轮询，进入活跃 run 的 Agent 页时按需开启
  if (typeof maybeAdjustAgentPolling === 'function') {
    maybeAdjustAgentPolling(sectionKey);
  }
}

function toggleLibrary(show) {
  const moduleList = document.getElementById('module-list');
  const libraryHead = document.querySelector('.library-head');
  const sidebarSearch = document.querySelector('.sidebar-search');
  // 用例目录已搬到各工作区中间区域，左侧只保留主导航。
  if (moduleList) moduleList.style.display = 'none';
  if (libraryHead) libraryHead.style.display = 'none';
  if (sidebarSearch) sidebarSearch.style.display = 'none';
}

function showFigmaPlan() {
  showToast('Figma 接入建议：先保存 Figma 文件链接和页面节点，服务端用 API 拉取节点文案、截图和组件层级后进入生成流程。');
}

function resetYamlToolbarForManager() {
  currentFile = null;
  editorDirty = false;
  editorInitialContent = '';
  const hideIds = [
    'btn-save',
    'btn-copy-file',
    'btn-move-file',
    'btn-rename-file',
    'btn-history-file',
    'btn-baseline-refs',
    'btn-generation-review',
    'btn-sonic-status',
    'btn-publish-sonic',
    'file-status-select',
    'btn-run-file',
    'btn-run-task',
    'btn-repair-task',
    'btn-repair-file',
    'toggle-refs-panel',
    'toggle-case-panel'
  ];
  hideIds.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });
  setFileContextVisible(false);
  updateToolbarState();
}

function resetYamlToolbarForDirectory() {
  currentFile = null;
  editorDirty = false;
  editorInitialContent = '';
  const hideIds = [
    'btn-save',
    'btn-copy-file',
    'btn-move-file',
    'btn-rename-file',
    'btn-history-file',
    'btn-baseline-refs',
    'btn-generation-review',
    'btn-sonic-status',
    'btn-publish-sonic',
    'file-status-select',
    'btn-run-file',
    'btn-run-task',
    'btn-repair-task',
    'btn-repair-file',
    'toggle-refs-panel',
    'toggle-case-panel'
  ];
  hideIds.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });
  setFileContextVisible(false);
  updateToolbarState();
}

function moduleDirectoryHtml(mod) {
  const files = modules[mod] || [];
  const app = moduleApp(mod);
  const appText = app ? `${app.name || app.package} · ${app.package}` : '未绑定应用，可在应用分组里维护包名和中文名';
  const moduleStats = mergeYamlStats(files.map(file => yamlStatsForFile(mod, file)));
  const loadedInModule = files.filter(file => yamlStatsForFile(mod, file).loaded).length;
  const statsText = loadedInModule >= files.length
    ? '等级统计已完成'
    : `等级统计加载中 ${loadedInModule}/${files.length}`;
  const visibleFiles = files
    .filter(file => yamlStatsMatchesFilter(yamlStatsForFile(mod, file), modulePriorityFilter))
    .sort((a, b) => yamlStatsRank(yamlStatsForFile(mod, b)) - yamlStatsRank(yamlStatsForFile(mod, a)) || a.localeCompare(b, 'zh-CN'));
  const pageInfo = pagedItems(visibleFiles, moduleDirectoryPage, MODULE_DIRECTORY_PAGE_SIZE);
  moduleDirectoryPage = pageInfo.page;
  const cards = pageInfo.items.map(file => {
    const meta = fileMeta(mod, file);
    const job = latestJobForFile(mod, file) || {};
    const status = job.status || '';
    const stats = yamlStatsForFile(mod, file);
    const hotClass = stats.p0 ? 'hot-p0' : (stats.p1 ? 'hot-p1' : (stats.smoke ? 'hot-smoke' : ''));
    return `
      <div class="module-file-card ${hotClass}">
        <div class="module-file-name">${escapeHtml(file)}</div>
        <div class="module-file-priority">${prioritySummaryHtml(stats, true)}</div>
        <div class="module-file-meta">
          状态：${escapeHtml(lifecycleText(meta.status))}${status ? ` · 最近执行：${escapeHtml(jobStatusText(status))}` : ''}<br>
          ${job.finished_at || job.updated_at ? `时间：${escapeHtml(job.finished_at || job.updated_at)}` : '尚无执行记录'}
        </div>
        <div class="module-file-actions">
          <button class="btn-sm primary" onclick="openFile(${jsArg(mod)}, ${jsArg(file)})">编辑</button>
          <button class="btn-sm success" onclick="openFile(${jsArg(mod)}, ${jsArg(file)}).then(opened=>opened&&showRunCurrentFile())">执行</button>
          <button class="btn-sm" onclick="openFile(${jsArg(mod)}, ${jsArg(file)}).then(opened=>opened&&showFileHistory())">历史</button>
        </div>
      </div>
    `;
  }).join('');
  return `
    <div class="module-directory">
      <div class="module-directory-head">
        <div class="module-directory-title">
          <h2>${escapeHtml(mod)}</h2>
          <p>${escapeHtml(appText)}<br>共 ${files.length} 个 YAML，筛选后 ${visibleFiles.length} 个，本页显示 ${pageInfo.total ? pageInfo.start + 1 : 0}-${pageInfo.end} 个。${escapeHtml(statsText)}。</p>
          <div class="module-priority-summary">${prioritySummaryHtml(moduleStats)}</div>
          <div class="module-priority-tools">
            ${['all','hot','p0','p1','smoke'].map(filter => `<button class="priority-filter-btn ${modulePriorityFilter === filter ? 'active' : ''}" onclick="setModulePriorityFilter(${jsArg(filter)})">${modulePriorityFilterLabel(filter)}</button>`).join('')}
          </div>
        </div>
        <div class="module-directory-actions">
          <button class="btn-sm" onclick="selectCurrentModuleFiles()">全选模块文件</button>
          <button class="btn-sm success" onclick="publishCurrentModuleToSonic()">同步当前模块至 Sonic 平台</button>
          <button class="btn-sm" onclick="showAddTask()">新建 YAML</button>
          <button class="btn-sm" onclick="showUpload()">上传 YAML</button>
          <button class="btn-sm danger" onclick="deleteCurrentModule()">删除模块</button>
        </div>
      </div>
      ${files.length ? (visibleFiles.length ? `<div class="module-file-grid">${cards}</div>${paginationHtml(pageInfo, 'setModuleDirectoryPage')}` : `<div class="workflow-guide"><div class="workflow-hero"><h2>没有匹配 ${escapeHtml(modulePriorityFilterLabel(modulePriorityFilter))} 的 YAML</h2><p>可以切回全部，或者先在 YAML 编辑页调整用例等级。</p></div></div>`) : '<div class="workflow-guide"><div class="workflow-hero"><h2>这个模块还没有 YAML</h2><p>可以新建、上传，或者从需求/设计稿生成一个可执行 YAML。</p></div></div>'}
    </div>
  `;
}

async function showModuleDirectory(mod) {
  if (!mod || !modules[mod]) return;
  if (!(await saveEditorBeforeNavigation())) return;
  activeWorkspaceMode = '';
  if (currentModule !== mod) resetModuleDirectoryPage();
  currentModule = mod;
  resetYamlToolbarForDirectory();
  if (activeWorkflow === 'assets') {
    renderWorkflowNav();
    renderModules();
    showAssetsCenter();
    refreshModuleDirectoryStats(mod).catch(() => {});
    return;
  }
  if (!['generate', 'execute', 'repair', 'baseline'].includes(activeWorkflow)) {
    setActiveWorkflow('baseline');
  } else {
    renderWorkflowNav();
  }
  document.getElementById('toolbar-path').innerHTML = `<span>📁</span> ${escapeHtml(mod)}`;
  document.getElementById('toolbar-help').textContent = '当前是模块目录页；点击 YAML 文件进入编辑，或在这里进行模块级批量管理。';
  document.getElementById('file-info').textContent = `${mod} · ${modules[mod].length} 个 YAML`;
  const area = document.getElementById('editor-area');
  area.className = 'editor-area';
  area.innerHTML = moduleDirectoryHtml(mod);
  updateToolbarState();
  renderModules();
  refreshModuleDirectoryStats(mod).catch(() => {});
}

async function showKnowledgeManager(returnWorkflow = '') {
  setActiveWorkflow('assets');
  resetYamlToolbarForManager();
  currentModule = currentModule || Object.keys(modules)[0] || null;
  document.getElementById('toolbar-path').innerHTML = '<span>📚</span> 页面知识库';
  document.getElementById('toolbar-help').textContent = '集中维护 APP 页面、Figma 设计稿、测试库和基线库。';
  document.getElementById('file-info').textContent = '页面知识库';
  const area = document.getElementById('editor-area');
  area.className = 'editor-area';
  area.innerHTML = knowledgeManagerHtml(returnWorkflow);
  updateToolbarState('页面知识库');
  renderModules();
  await refreshKnowledgeManager();
}

async function refreshKnowledgeManager() {
  if (!managerKnowledgeAppsLoaded) {
    await loadKnowledgeApps();
    managerKnowledgeAppsLoaded = true;
  } else {
    await loadKnowledgeApps();
  }
  renderKnowledgeManagerFilters();
  await refreshKnowledgeManagerPages();
}

async function refreshKnowledgeManagerIfVisible() {
  if (!document.querySelector('.knowledge-manager')) return;
  await refreshKnowledgeManager();
}

function renderKnowledgeManagerFilters() {
  const appSelect = document.getElementById('km-app');
  const moduleSelect = document.getElementById('km-module');
  if (!appSelect || !moduleSelect) return;
  const currentApp = currentModuleAppPackage() || document.getElementById('knowledge-app-package')?.value.trim() || 'com.kfb.model';
  const apps = allAppPackages();
  appSelect.innerHTML = apps.map(app => `<option value="${escapeHtml(app)}">${escapeHtml(appDisplayLabel(app))}</option>`).join('');
  if (apps.includes(currentApp)) appSelect.value = currentApp;
  renderKnowledgeManagerModuleOptions(appSelect.value, currentModule);
}

function renderKnowledgeManagerModuleOptions(appPackage, preferredModule = '') {
  const moduleSelect = document.getElementById('km-module');
  if (!moduleSelect) return;
  const availableModules = Object.keys(modules)
    .filter(mod => !isAssetHistoryModule(mod) && (!appPackage || moduleAppPackage(mod) === appPackage))
    .sort((a,b)=>a.localeCompare(b,'zh-CN'));
  moduleSelect.innerHTML = '<option value="">全部模块</option>' + availableModules.map(mod => `<option value="${escapeHtml(mod)}">${escapeHtml(mod)}</option>`).join('');
  moduleSelect.value = availableModules.includes(preferredModule) ? preferredModule : '';
}

function syncKnowledgeManagerAppFromModule() {
  const mod = document.getElementById('km-module')?.value || '';
  const pkg = moduleAppPackage(mod);
  if (pkg) document.getElementById('km-app').value = pkg;
}

function handleKnowledgeManagerAppChange() {
  const app = document.getElementById('km-app')?.value || '';
  const moduleSelect = document.getElementById('km-module');
  const mod = moduleSelect?.value || '';
  renderKnowledgeManagerModuleOptions(app, mod);
  refreshKnowledgeManagerPages();
}

async function refreshKnowledgeManagerPages() {
  const appPackage = document.getElementById('km-app')?.value || currentModuleAppPackage() || 'com.kfb.model';
  const tier = document.getElementById('km-tier')?.value || 'all';
  const list = document.getElementById('km-list');
  if (list) list.innerHTML = '<div class="generate-knowledge-empty">正在加载页面知识...</div>';
  try {
    const data = await apiRequest(`/knowledge/pages?app_package=${encodeURIComponent(appPackage)}&tier=${encodeURIComponent(tier)}`);
    managerKnowledgePages = data.pages || [];
    renderKnowledgeManagerCards();
  } catch(e) {
    managerKnowledgePages = [];
    if (list) list.innerHTML = `<div class="generate-knowledge-empty">${escapeHtml(e.message || '读取页面知识失败')}</div>`;
  }
}

function renderKnowledgeManagerCards() {
  const list = document.getElementById('km-list');
  if (!list) return;
  const moduleFilter = document.getElementById('km-module')?.value || '';
  const keyword = (document.getElementById('km-search')?.value || '').trim().toLowerCase();
  const moduleText = moduleFilter ? `${moduleFilter} ` : '';
  const pages = managerKnowledgePages.filter(page => {
    const haystack = [
      moduleText,
      page.page_name,
      page.page_id,
      page.route,
      page.description,
      (page.key_elements || []).join(' '),
      (page.common_assertions || []).join(' '),
      page.tier
    ].join(' / ').toLowerCase();
    return !keyword || haystack.includes(keyword);
  });
  if (!pages.length) {
    list.innerHTML = '<div class="generate-knowledge-empty">没有匹配的页面知识。可以新建页面或导入 Figma。</div>';
    return;
  }
  list.innerHTML = pages.map(page => `
    <div class="knowledge-card">
      <div class="knowledge-card-title">
        <div class="knowledge-card-name">${escapeHtml(page.page_name || page.page_id)}</div>
        <span class="knowledge-badge ${page.tier === 'baseline' ? 'baseline' : ''}">${page.tier === 'baseline' ? '基线库' : '测试库'}</span>
      </div>
      <div class="knowledge-card-meta">${escapeHtml(page.route || page.page_id || '无路径说明')}</div>
      <div class="knowledge-card-desc">${escapeHtml(page.description || (page.key_elements || []).slice(0, 6).join('、') || '未维护页面说明')}</div>
      <div class="knowledge-card-actions">
        <button class="btn-sm" onclick="openKnowledgePageEditor(${jsArg(page.page_id)})">编辑</button>
        <button class="btn-sm" onclick="toggleManagerKnowledgeTier(${jsArg(page.page_id)})">${page.tier === 'baseline' ? '移回测试库' : '标记基线'}</button>
        <button class="btn-sm danger" onclick="deleteManagerKnowledgePage(${jsArg(page.app_package)}, ${jsArg(page.page_id)})">删除</button>
      </div>
    </div>
  `).join('');
}

async function openKnowledgeQuickCreate() {
  const app = document.getElementById('km-app')?.value || currentModuleAppPackage() || 'com.kfb.model';
  await showKnowledge({preserveWorkflow: true, appPackage: app});
  clearKnowledgeForm();
}

async function openKnowledgeFigmaImport(returnWorkflow = '') {
  const app = document.getElementById('km-app')?.value || currentModuleAppPackage() || 'com.kfb.model';
  await showKnowledge({preserveWorkflow: true, appPackage: app});
  document.getElementById('figma-url')?.focus();
}

async function openKnowledgePageEditor(pageId) {
  const app = document.getElementById('km-app')?.value || 'com.kfb.model';
  await showKnowledge({preserveWorkflow: true, appPackage: app});
  editKnowledgePage(pageId);
}

async function toggleManagerKnowledgeTier(pageId) {
  const page = managerKnowledgePages.find(item => item.page_id === pageId);
  if (!page) return;
  const nextTier = page.tier === 'baseline' ? 'test' : 'baseline';
  try {
    const payload = {...page, tier: nextTier, screenshot: null};
    const data = await apiRequest('/knowledge/page', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    await refreshKnowledgeManager();
    showToast(nextTier === 'baseline' ? '✓ 已标记为基线库' : '✓ 已移回测试库', 'success');
  } catch(e) {
    showToast(e.message || '切换知识库类型失败', 'error');
  }
}

async function deleteManagerKnowledgePage(appPackage, pageId) {
  if (!confirm(`删除页面知识「${pageId}」？`)) return;
  try {
    await apiRequest(`/knowledge/page?app_package=${encodeURIComponent(appPackage)}&page_id=${encodeURIComponent(pageId)}`, { method: 'DELETE' });
    await refreshKnowledgeManager();
    showToast('✓ 已删除页面知识', 'success');
  } catch(e) {
    showToast(e.message || '删除失败', 'error');
  }
}

function showIntegrationPlan() {
  showToast('外部平台建议：先稳定 Runner 回传，再接 Figma 设计源和飞书缺陷平台。');
}

function guideToYamlAssets(message) {
  const text = String(message || '请先从“用例资产”打开一个 YAML 文件');
  if (activeWorkflow === 'assets') {
    showToast(text, 'warn', 6000);
    return;
  }
  Promise.resolve(activateWorkflow('assets'))
    .then(() => showToast(text, 'warn', 6000))
    .catch(error => showToast(error?.message || text, 'error', 6000));
}

function requireCurrentYaml(actionName='操作') {
  if (currentModule && currentFile) return true;
  guideToYamlAssets(`请先从“用例资产”打开一个 YAML 文件，再进行${actionName}`);
  return false;
}

function safeRunCurrentFile() {
  if (!requireCurrentYaml('整文件执行')) return;
  showRunCurrentFile();
}

function safeRunSelectedTask() {
  if (!requireCurrentYaml('单条执行')) return;
  showRunSelectedTask();
}

function safeRepairCurrentFile() {
  if (!requireCurrentYaml('文件修复')) return;
  repairCurrentFile();
}

function safeRepairSelectedTask() {
  if (!requireCurrentYaml('单条修复')) return;
  repairSelectedTask();
}

function updateRepairProgress(button, progress, message) {
  const safeProgress = Math.max(0, Math.min(100, Math.round(Number(progress || 0))));
  if (button) button.textContent = `修复中 ${safeProgress}%`;
  const info = document.getElementById('file-info');
  if (info) info.textContent = `${message || '正在修复'} · ${safeProgress}%`;
  updateToolbarState(`修复 ${safeProgress}%`);
}

function repairResultText(data) {
  const parts = [];
  if (data.mode) parts.push(`模式：${data.mode === 'static' ? '静态体检' : data.mode}`);
  if (data.module || data.file) parts.push(`文件：${data.module || currentModule}/${data.file || currentFile}`);
  if (data.taskName || data.task_name) parts.push(`用例：${data.taskName || data.task_name}`);
  if (typeof data.changed_line_count !== 'undefined') parts.push(`改动行数：${data.changed_line_count}`);
  if (data.before_version?.id) parts.push(`修复前版本：${data.before_version.id}`);
  if (data.repair_dir) parts.push(`修复目录：${data.repair_dir}`);
  return parts.join('\n');
}

function showRepairResult(data, title='AI 修复结果') {
  const modal = document.getElementById('modal-repair-result');
  const titleEl = document.getElementById('repair-result-title');
  const body = document.getElementById('repair-result-summary');
  if (!modal || !titleEl || !body) return;
  const changes = Array.isArray(data.changes) ? data.changes.filter(Boolean) : [];
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
  const yamlWarnings = Array.isArray(data.yamlCheck?.warnings) ? data.yamlCheck.warnings.filter(Boolean) : [];
  const safetyWarnings = Array.isArray(data.safetyCheck?.warnings) ? data.safetyCheck.warnings.filter(Boolean) : [];
  const business = data.businessFlowCheck || {};
  const businessIssues = []
    .concat(business.missing || [])
    .concat(business.inversions || [])
    .concat(business.warnings || [])
    .filter(Boolean);
  const nextJob = data.next_job || {};
  const nextJobId = nextJob.job_id || data.next_job_id || '';
  const summaryText = repairResultText(data) || '已完成修复并重新打开当前 YAML。';
  const changeHtml = changes.length
    ? `<div class="repair-change-list">${changes.map(item => `<div class="repair-change-item">${escapeHtml(item)}</div>`).join('')}</div>`
    : '<div class="repair-result-box">后端未返回具体变更点；请结合历史版本或当前 YAML 内容复核。</div>';
  const checkTips = warnings.concat(yamlWarnings, safetyWarnings, businessIssues).slice(0, 8);
  const warningHtml = checkTips.length
    ? `<div class="repair-result-box"><strong>检查提示</strong>${escapeHtml(checkTips.join('\n'))}</div>`
    : '';
  const diffHtml = data.diff_summary
    ? `<div class="repair-result-box"><strong>Diff 摘要</strong><pre>${escapeHtml(data.diff_summary)}</pre></div>`
    : '';
  const nextJobHtml = nextJobId
    ? `<button class="btn-sm success" onclick="focusJob(${jsArg(nextJobId)});closeModal('modal-repair-result')">查看重跑任务</button>`
    : '';
  titleEl.textContent = title;
  body.innerHTML = `
    <div class="repair-result-box"><strong>结果摘要</strong>${escapeHtml(summaryText)}</div>
    <div class="repair-result-box"><strong>主要变更</strong>${changeHtml}</div>
    ${warningHtml}
    ${diffHtml}
    <div class="repair-result-actions">
      ${nextJobHtml}
      <button class="btn-sm" onclick="closeModal('modal-repair-result');showFileHistory()">历史版本</button>
    </div>
  `;
  modal.classList.add('show');
}

function safeShowBaselineRefs() {
  if (!requireCurrentYaml('基线辅助截图绑定')) return;
  showBaselineRefs();
}

function safeShowFileHistory() {
  if (!requireCurrentYaml('历史版本查看')) return;
  showFileHistory();
}

function renderAppFilter() {
  const filter = document.getElementById('app-filter');
  if (!filter) return;
  const previous = filter.value;
  filter.innerHTML = '<option value="">全部应用</option>';
  taskApps.forEach(app => {
    const opt = document.createElement('option');
    opt.value = app.package;
    opt.textContent = `${app.name || app.package} (${(app.modules || []).length})`;
    filter.appendChild(opt);
  });
  if (previous && taskApps.some(app => app.package === previous)) filter.value = previous;
}

function latestJobForFile(mod, file) {
  for (let i = latestJobs.length - 1; i >= 0; i--) {
    const job = latestJobs[i];
    if (job.module === mod && job.file === file) return job;
  }
  return null;
}

function setLibraryView(view) {
  libraryView = view || 'module';
  resetAssetListPage();
  resetModuleDirectoryPage();
  document.querySelectorAll('.library-view-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.libraryView === libraryView);
  });
  renderModules();
}

function moduleFileRows() {
  const rows = [];
  Object.entries(modules).forEach(([mod, files]) => {
    files.forEach(file => {
      const job = latestJobForFile(mod, file) || {};
      rows.push({
        mod,
        file,
        job,
        meta: fileMeta(mod, file),
        time: Date.parse((job.finished_at || job.updated_at || job.started_at || '').replace(' ', 'T')) || 0
      });
    });
  });
  return rows;
}

function clampListPage(page, total, pageSize) {
  const totalPages = Math.max(1, Math.ceil(Number(total || 0) / Number(pageSize || 1)));
  return Math.min(Math.max(1, Number(page || 1)), totalPages);
}

function pagedItems(items, page, pageSize) {
  const all = Array.isArray(items) ? items : [];
  const size = Math.max(1, Number(pageSize || 1));
  const current = clampListPage(page, all.length, size);
  const start = (current - 1) * size;
  const end = Math.min(all.length, start + size);
  return {
    items: all.slice(start, end),
    page: current,
    pageSize: size,
    total: all.length,
    totalPages: Math.max(1, Math.ceil(all.length / size)),
    start,
    end,
  };
}

function paginationHtml(info, setterName) {
  if (!info || info.total <= info.pageSize) return '';
  const from = info.total ? info.start + 1 : 0;
  return `
    <div class="list-pagination">
      <span>显示 ${from}-${info.end} / ${info.total}</span>
      <div>
        <button class="btn-sm" onclick="${setterName}(${info.page - 1})" ${info.page <= 1 ? 'disabled' : ''}>上一页</button>
        <strong>${info.page} / ${info.totalPages}</strong>
        <button class="btn-sm" onclick="${setterName}(${info.page + 1})" ${info.page >= info.totalPages ? 'disabled' : ''}>下一页</button>
      </div>
    </div>
  `;
}

function resetAssetListPage() {
  assetListPage = 1;
}

function setAssetListPage(page) {
  assetListPage = page;
  showAssetsCenter();
}

function resetModuleDirectoryPage() {
  moduleDirectoryPage = 1;
}

function setModuleDirectoryPage(page) {
  moduleDirectoryPage = page;
  if (currentModule && modules[currentModule] && !hasOpenEditor()) {
    const area = document.getElementById('editor-area');
    if (area) area.innerHTML = moduleDirectoryHtml(currentModule);
  }
}

function assetRowsForCurrentFilters() {
  const keyword = (document.getElementById('asset-search')?.value || document.getElementById('task-search')?.value || '').trim().toLowerCase();
  const appFilter = document.getElementById('asset-app-filter')?.value || document.getElementById('app-filter')?.value || '';
  const selectedApp = taskApps.find(app => app.package === appFilter);
  const allowedModules = selectedApp ? new Set(selectedApp.modules || []) : null;
  let rows = moduleFileRows();
  if (allowedModules) rows = rows.filter(row => allowedModules.has(row.mod));
  rows = rows.filter(row => assetModuleScope === 'history'
    ? isAssetHistoryModule(row.mod)
    : !isAssetHistoryModule(row.mod));
  if (currentModule && modules[currentModule]) rows = rows.filter(row => row.mod === currentModule);
  if (libraryView === 'recent') rows = rows.filter(row => row.time > 0).sort((a, b) => b.time - a.time);
  else if (libraryView === 'failed') rows = rows.filter(row => row.job.status === 'failed').sort((a, b) => b.time - a.time);
  else if (libraryView === 'baseline') rows = rows.filter(row => ['baseline', 'active'].includes(row.meta.status || '')).sort((a, b) => a.mod.localeCompare(b.mod, 'zh-CN'));
  else rows = rows.sort((a, b) => a.mod.localeCompare(b.mod, 'zh-CN') || a.file.localeCompare(b.file, 'zh-CN'));
  if (keyword) {
    rows = rows.filter(row => `${row.mod}/${row.file}/${lifecycleText(row.meta.status)}/${jobStatusText(row.job.status || '')}`.toLowerCase().includes(keyword));
  }
  return rows;
}

function showAllAssetModules() {
  assetModuleScope = 'business';
  currentModule = null;
  currentFile = null;
  resetAssetListPage();
  resetYamlToolbarForManager();
  renderModules();
  showAssetsCenter();
}

function selectCurrentAssetRows() {
  const rows = assetRowsForCurrentFilters();
  rows.forEach(row => selectedFiles.add(fileKey(row.mod, row.file)));
  renderModules();
  showAssetsCenter();
  showToast(`已选择当前列表 ${rows.length} 个 YAML`, 'success');
}

function toggleCurrentAssetRows(checked) {
  const rows = assetRowsForCurrentFilters();
  rows.forEach(row => {
    const key = fileKey(row.mod, row.file);
    if (checked) selectedFiles.add(key);
    else selectedFiles.delete(key);
  });
  renderModules();
  showAssetsCenter();
  showToast(checked ? `已选择当前列表 ${rows.length} 个 YAML` : '已取消当前列表选择', 'success');
}

function clearAssetSelection() {
  clearSelectedFiles();
  showAssetsCenter();
}

function assetFileOp(mod, file, op) {
  if (!requireUiEditPermission()) return;
  if (['move', 'rename'].includes(op) && !requireUiDeletePermission()) return;
  currentModule = mod;
  currentFile = file;
  renderModules();
  updateToolbarState();
  showFileOp(op);
}

async function deleteAssetFile(mod, file) {
  if (!requireUiDeletePermission()) return;
  await deleteFile(mod, file);
  if (activeWorkflow === 'assets') showAssetsCenter();
}

function showAssetsCenter() {
  const area = document.getElementById('editor-area');
  if (!area) return;
  const search = document.getElementById('asset-search');
  const searchSelection = search && document.activeElement === search
    ? { start: search.selectionStart, end: search.selectionEnd, direction: search.selectionDirection }
    : null;
  if (!AppState.loaded.modules && AppState.loading.modules) {
    area.className = 'editor-area assets-center';
    area.innerHTML = `
      <div class="assets-page">
        <div class="assets-hero">
          <div>
            <div class="workflow-kicker">用例资产 · YAML 文件 / 状态 / 最近执行</div>
            <h2>用例资产</h2>
            <p>正在读取模块、YAML 状态和最近执行结果。</p>
          </div>
        </div>
        <div class="job-empty"><div class="loading-spinner"></div>正在加载 YAML 用例，请稍候...</div>
      </div>`;
    return;
  }
  const appValue = document.getElementById('asset-app-filter')?.value || document.getElementById('app-filter')?.value || '';
  const searchValue = document.getElementById('asset-search')?.value || document.getElementById('task-search')?.value || '';
  const filterKey = `${appValue}::${searchValue}::${currentModule || ''}::${libraryView}::${assetModuleScope}`;
  if (lastAssetFilterKey && lastAssetFilterKey !== filterKey) resetAssetListPage();
  lastAssetFilterKey = filterKey;
  const rows = assetRowsForCurrentFilters();
  const selectedInRows = selectedAssetRowsForCurrentFilters(rows);
  const selectedTotal = selectedSonicFiles().length;
  const pageInfo = pagedItems(rows, assetListPage, ASSET_PAGE_SIZE);
  assetListPage = pageInfo.page;
  const pageRows = pageInfo.items;
  const allRowsSelected = rows.length > 0 && rows.every(row => selectedFiles.has(fileKey(row.mod, row.file)));
  const summary = {
    total: rows.length,
    failed: rows.filter(row => row.job.status === 'failed').length,
    baseline: rows.filter(row => ['baseline', 'active'].includes(row.meta.status || '')).length,
    selected: selectedInRows.length,
    selectedTotal
  };
  const businessModules = Object.entries(modules).filter(([mod, files]) => !isAssetHistoryModule(mod) && files.length > 0);
  const historyModules = Object.entries(modules).filter(([mod]) => isAssetHistoryModule(mod));
  const moduleCount = currentModule ? 1 : (assetModuleScope === 'history' ? historyModules.length : businessModules.length);
  const scopeTitle = assetModuleScope === 'history' ? 'AI 生成/修复历史' : '业务与基线模块';
  area.className = 'editor-area assets-center';
  area.innerHTML = `
    <div class="assets-page">
      <div class="assets-hero">
        <div>
          <div class="workflow-kicker">用例资产 · YAML 文件 / 状态 / 最近执行</div>
          <h2>用例资产</h2>
          <p>左侧用于快速筛选模块；这里集中查看、打开、批量选择和维护 YAML，不需要在长目录里一直下滑。</p>
        </div>
        <div class="assets-actions">
          <button class="btn-sm primary" onclick="showAddTask()">新建 YAML</button>
          <button class="btn-sm" onclick="showUpload()">上传 YAML</button>
          <button class="btn-sm" onclick="showAllAssetModules()">查看全部模块</button>
        </div>
      </div>
      <div class="assets-summary">
        <div><strong>${summary.total}</strong><span>${assetModuleScope === 'history' ? '历史 YAML' : '当前 YAML'}</span></div>
        <div><strong>${moduleCount}</strong><span>${currentModule ? '当前模块' : '模块数'}</span></div>
        <div><strong>${summary.baseline}</strong><span>已入库/基线</span></div>
        <div><strong>${summary.failed}</strong><span>最近失败</span></div>
        <div><strong>${summary.selected}</strong><span>当前已选</span></div>
        ${summary.selectedTotal !== summary.selected ? `<div><strong>${summary.selectedTotal}</strong><span>全部已选</span></div>` : ''}
      </div>
      <div class="assets-browser">
        <div class="assets-filter-panel">
          <div class="assets-filter-head">
            <div>
              <strong>用例目录</strong>
              <span>按应用、模块和关键词筛选</span>
            </div>
            <button class="btn-sm" onclick="loadModules({force:true})">刷新</button>
          </div>
          <div class="assets-filter-controls">
            <select id="asset-app-filter" onchange="syncAssetFiltersToSidebar();resetAssetListPage();showAssetsCenter();">
              <option value="">全部应用</option>
              ${taskApps.map(app => `<option value="${escapeHtml(app.package)}" ${app.package === appValue ? 'selected' : ''}>${escapeHtml(app.name || app.package)}</option>`).join('')}
            </select>
            <input id="asset-search" type="text" value="${escapeHtml(searchValue)}" placeholder="搜索 YAML、模块、状态..." oninput="syncAssetFiltersToSidebar();resetAssetListPage();showAssetsCenter();">
          </div>
          <div class="library-view-row assets-view-row">
            ${[
              ['module', '模块'],
              ['recent', '最近'],
              ['failed', '失败'],
              ['baseline', '基线']
            ].map(([key, label]) => `<button class="library-view-btn ${libraryView === key ? 'active' : ''}" data-library-view="${key}" onclick="setLibraryView(${jsArg(key)})">${label}</button>`).join('')}
          </div>
          <div class="assets-module-list">
            ${assetModuleListHtml()}
          </div>
        </div>
        <div class="assets-table-panel">
          <div class="assets-table-head">
            <div>
              <strong>${currentModule ? escapeHtml(currentModule) : scopeTitle}</strong>
              <span>${escapeHtml(libraryView === 'module' ? '按模块' : ({recent: '最近', failed: '失败', baseline: '基线'}[libraryView] || libraryView))}</span>
            </div>
            <div class="assets-actions">
              <button class="btn-sm" onclick="selectCurrentAssetRows()">选择当前列表</button>
              ${currentModule ? `<button class="btn-sm" onclick="selectCurrentModuleFiles();showAssetsCenter()">全选当前模块</button>` : ''}
              <button class="btn-sm" onclick="clearAssetSelection()">清空选择</button>
              <button class="btn-sm success" data-action-permission="platform.configure" onclick="publishSelectedFilesToSonic()" ${summary.selected ? '' : 'disabled'}>同步当前已选至 Sonic 平台</button>
              ${currentModule ? `<button class="btn-sm success" data-action-permission="platform.configure" onclick="publishCurrentModuleToSonic()">同步当前模块至 Sonic 平台</button>` : ''}
              <button class="btn-sm" data-action-permission="ui.edit ui.delete" onclick="showBatchMove()" ${summary.selected ? '' : 'disabled'}>批量移动</button>
              <button class="btn-sm danger" data-action-permission="ui.delete" onclick="deleteSelectedFiles()" ${summary.selected ? '' : 'disabled'}>批量删除</button>
              ${currentModule ? `<button class="btn-sm danger" data-action-permission="platform.configure" onclick="deleteCurrentModule()">删除当前模块</button>` : ''}
            </div>
          </div>
          <div class="assets-table-wrap">
            ${rows.length ? `
              <table class="assets-table asset-library-table">
                <colgroup>
                  <col class="asset-col-select">
                  <col class="asset-col-file">
                  <col class="asset-col-module">
                  <col class="asset-col-status">
                  <col class="asset-col-run">
                  <col class="asset-col-sonic">
                  <col class="asset-col-cases">
                  <col class="asset-col-actions">
                </colgroup>
                <thead><tr>
                  <th class="assets-select-cell"><input class="task-check" type="checkbox" title="全选当前列表" ${allRowsSelected ? 'checked' : ''} onchange="toggleCurrentAssetRows(this.checked)"></th>
                  <th>YAML 文件</th><th>模块</th><th>状态</th><th>最近执行</th><th>Sonic</th><th>用例</th><th>操作</th>
                </tr></thead>
                <tbody>
                  ${pageRows.map(row => {
                    const key = fileKey(row.mod, row.file);
                    const stats = yamlStatsForFile(row.mod, row.file);
                    const sonic = sonicFileSummary(row.mod, row.file);
                    return `
                      <tr class="${currentFile === row.file && currentModule === row.mod ? 'active' : ''}">
                        <td><input class="task-check" type="checkbox" ${selectedFiles.has(key) ? 'checked' : ''} onclick="toggleFileSelected(${jsArg(row.mod)},${jsArg(row.file)},this.checked);showAssetsCenter();"></td>
                        <td>
                          <button class="asset-file-link" onclick="openFile(${jsArg(row.mod)},${jsArg(row.file)})">${escapeHtml(yamlDisplayName(row.file))}</button>
                          <div class="asset-file-path">${escapeHtml(row.file)}</div>
                        </td>
                        <td>${escapeHtml(row.mod)}</td>
                        <td><span class="asset-pill">${escapeHtml(lifecycleText(row.meta.status))}</span></td>
                        <td><span class="status-pill ${escapeHtml(row.job.status || '')}">${escapeHtml(jobStatusText(row.job.status || ''))}</span></td>
                        <td><span class="task-ext sonic ${escapeHtml(sonic.cls)}" title="${escapeHtml(sonic.title)}">${escapeHtml(sonic.text)}</span></td>
                        <td>${prioritySummaryHtml(stats, true)}</td>
                        <td class="asset-row-actions">
                          <button class="btn-sm" onclick="openFile(${jsArg(row.mod)},${jsArg(row.file)})">打开</button>
                          <button class="btn-sm" data-action-permission="ui.execute" onclick="openFile(${jsArg(row.mod)},${jsArg(row.file)}).then(opened=>opened&&showRunCurrentFile())">执行</button>
                          <button class="btn-sm" data-action-permission="ui.edit ui.delete" onclick="assetFileOp(${jsArg(row.mod)},${jsArg(row.file)},'rename')">重命名</button>
                          <button class="btn-sm" data-action-permission="ui.edit ui.delete" onclick="assetFileOp(${jsArg(row.mod)},${jsArg(row.file)},'move')">移动</button>
                          <button class="btn-sm danger" data-action-permission="ui.delete" onclick="deleteAssetFile(${jsArg(row.mod)},${jsArg(row.file)})">删除</button>
                        </td>
                      </tr>
                    `;
                  }).join('')}
                </tbody>
              </table>
            ` : `<div class="job-empty">没有匹配的 YAML。可以调整搜索/筛选，或新建一个 YAML。</div>`}
          </div>
          ${paginationHtml(pageInfo, 'setAssetListPage')}
        </div>
      </div>
    </div>
  `;
  document.getElementById('toolbar-path').innerHTML = '<span>📁</span> 用例资产';
  document.getElementById('toolbar-help').textContent = '集中管理 YAML 文件、模块、状态和最近执行结果；右侧执行面板已隐藏，资产页使用完整宽度。';
  document.getElementById('file-info').textContent = currentModule ? `用例资产 / ${currentModule}` : '用例资产';
  updateToolbarState();
  if (searchSelection) {
    const input = document.getElementById('asset-search');
    input?.focus({ preventScroll: true });
    input?.setSelectionRange(searchSelection.start, searchSelection.end, searchSelection.direction);
  }
}

function syncAssetFiltersToSidebar() {
  const assetApp = document.getElementById('asset-app-filter');
  const sidebarApp = document.getElementById('app-filter');
  if (assetApp && sidebarApp) sidebarApp.value = assetApp.value;
  const assetSearch = document.getElementById('asset-search');
  const sidebarSearch = document.getElementById('task-search');
  if (assetSearch && sidebarSearch) sidebarSearch.value = assetSearch.value;
}

function selectAssetModule(mod='') {
  assetModuleScope = 'business';
  currentModule = mod || null;
  currentFile = null;
  resetAssetListPage();
  resetYamlToolbarForManager();
  renderModules();
  showAssetsCenter();
}

function selectAssetModuleScope(scope='business') {
  assetModuleScope = scope === 'history' ? 'history' : 'business';
  currentModule = null;
  currentFile = null;
  resetAssetListPage();
  resetYamlToolbarForManager();
  renderModules();
  showAssetsCenter();
}

function isAssetHistoryModule(moduleName='') {
  const normalized = String(moduleName || '').trim();
  return /^AI_Agent_/i.test(normalized) || /^cache$/i.test(normalized);
}

function assetModuleListHtml() {
  const appFilter = document.getElementById('asset-app-filter')?.value || document.getElementById('app-filter')?.value || '';
  const selectedApp = taskApps.find(app => app.package === appFilter);
  const allowedModules = selectedApp ? new Set(selectedApp.modules || []) : null;
  const keyword = (document.getElementById('asset-search')?.value || document.getElementById('task-search')?.value || '').trim().toLowerCase();
  const allModuleRows = Object.entries(modules)
    .filter(([mod]) => !allowedModules || allowedModules.has(mod))
    .map(([mod, files]) => {
      const visibleCount = keyword ? files.filter(file => `${mod}/${file}`.toLowerCase().includes(keyword)).length : files.length;
      const failedCount = files.filter(file => latestJobForFile(mod, file)?.status === 'failed').length;
      const stats = mergeYamlStats(files.map(file => yamlStatsForFile(mod, file)));
      return { mod, files, visibleCount, failedCount, stats };
    })
    .sort((a, b) => a.mod.localeCompare(b.mod, 'zh-CN'));
  const moduleRows = allModuleRows
    .filter(row => !isAssetHistoryModule(row.mod) && row.files.length > 0)
    .filter(row => !keyword || row.visibleCount > 0);
  const historyRows = allModuleRows.filter(row => isAssetHistoryModule(row.mod));
  const visibleHistoryRows = historyRows.filter(row => !keyword || row.visibleCount > 0);
  const historyYamlCount = historyRows.reduce((sum, row) => sum + row.files.length, 0);
  const visibleHistoryYamlCount = visibleHistoryRows.reduce((sum, row) => sum + row.visibleCount, 0);
  const emptyHistoryCount = historyRows.filter(row => row.files.length === 0).length;
  return `
    <button class="asset-module-item ${assetModuleScope === 'business' && !currentModule ? 'active' : ''}" onclick="selectAssetModuleScope('business')">
      <span>业务与基线模块</span>
      <strong>${moduleRows.reduce((sum, row) => sum + row.files.length, 0)}</strong>
      <em>${moduleRows.length} 个有用例的模块</em>
    </button>
    ${moduleRows.map(row => `
      <button class="asset-module-item ${currentModule === row.mod ? 'active' : ''}" onclick="selectAssetModule(${jsArg(row.mod)})">
        <span>${escapeHtml(row.mod)}</span>
        <strong>${row.visibleCount}/${row.files.length}</strong>
        <em>${escapeHtml(prioritySummaryText(row.stats, true))}${row.failedCount ? ` · 失败 ${row.failedCount}` : ''}</em>
      </button>
    `).join('') || '<div class="job-empty">没有匹配的业务模块</div>'}
    <div class="asset-module-separator"><span>系统生成记录</span></div>
    <button class="asset-module-item asset-history-module ${assetModuleScope === 'history' ? 'active' : ''}" onclick="selectAssetModuleScope('history')">
      <span>AI 生成/修复历史</span>
      <strong>${keyword ? visibleHistoryYamlCount : historyYamlCount}</strong>
      <em>${historyRows.length} 个历史模块 · ${historyYamlCount} 个 YAML · ${emptyHistoryCount} 个空模块</em>
    </button>
    ${emptyHistoryCount ? `
      <button class="asset-history-cleanup" type="button" data-action-permission="ui.delete" onclick="cleanupEmptyAssetHistoryModules(event)">
        清理 ${emptyHistoryCount} 个空历史模块
      </button>
    ` : ''}
  `;
}

async function cleanupEmptyAssetHistoryModules(event) {
  event?.stopPropagation?.();
  if (!requireUiDeletePermission()) return;
  const emptyModules = Object.entries(modules)
    .filter(([mod, files]) => isAssetHistoryModule(mod) && files.length === 0)
    .map(([mod]) => mod)
    .sort((a, b) => a.localeCompare(b, 'zh-CN'));
  if (!emptyModules.length) {
    showToast('没有可清理的空历史模块', 'info');
    return;
  }
  const confirmed = confirm(
    `确认清理 ${emptyModules.length} 个空的 AI 生成/修复历史模块？\n\n` +
    `将删除：\n${emptyModules.map(mod => `• ${mod}`).join('\n')}\n\n` +
    '这里只删除空目录，不会删除任何 YAML。'
  );
  if (!confirmed) return;
  const failedModules = [];
  for (const mod of emptyModules) {
    try {
      await apiRequest(`/module?module=${encodeURIComponent(mod)}`, { method: 'DELETE' });
      delete modules[mod];
    } catch (error) {
      failedModules.push(`${mod}：${error?.message || error}`);
    }
  }
  renderModules();
  showAssetsCenter();
  const deletedCount = emptyModules.length - failedModules.length;
  if (failedModules.length) {
    showToast(`已清理 ${deletedCount} 个，${failedModules.length} 个失败：${failedModules.join('；')}`, 'error');
    return;
  }
  showToast(`已清理 ${deletedCount} 个空历史模块`, 'success');
}

function sonicFileSummary(mod, file) {
  const rows = sonicCaseRows.filter(row => row.module === mod && row.file === file && !row.error);
  if (!rows.length) return { text: '未同步', cls: 'missing', title: '未解析到 Sonic 可同步用例，或尚未同步' };
  const published = rows.filter(row => row.step_state === 'bridge' || (row.sonic || {}).step_state === 'bridge' || (row.sonic || {}).status === 'published').length;
  const failed = rows.filter(row => row.step_state === 'failed' || (row.sonic || {}).status === 'failed').length;
  const legacy = rows.filter(row => row.step_state === 'legacy' || (row.sonic || {}).step_state === 'legacy' || (row.sonic || {}).status === 'legacy').length;
  const mixed = rows.filter(row => row.step_state === 'mixed' || (row.sonic || {}).step_state === 'mixed' || (row.sonic || {}).status === 'mixed').length;
  if (failed) return { text: '同步失败', cls: 'failed', title: `${failed}/${rows.length} 条同步至 Sonic 平台失败` };
  if (mixed) return { text: '待清理', cls: 'mixed', title: `${mixed}/${rows.length} 条存在旧/重复执行步骤，请重新同步清理` };
  if (legacy) return { text: '旧模板', cls: 'legacy', title: `${legacy}/${rows.length} 条仍是 Sonic 旧模板` };
  if (published === rows.length) return { text: '已同步', cls: 'published', title: `${published}/${rows.length} 条已同步至 Sonic 平台` };
  if (published > 0) return { text: `同步 ${published}/${rows.length}`, cls: 'partial', title: `${published}/${rows.length} 条已同步至 Sonic 平台` };
  return { text: '未同步', cls: 'missing', title: `0/${rows.length} 条同步至 Sonic 平台` };
}

function sonicBadgeHtml(mod, file) {
  const summary = sonicFileSummary(mod, file);
  return `<span class="task-ext sonic ${escapeHtml(summary.cls)}" title="${escapeHtml(summary.title)}">${escapeHtml(summary.text)}</span>`;
}

function yamlStatsKey(mod, file) {
  return `${mod}::${file}`;
}

function emptyYamlStats() {
  return { total: 0, p0: 0, p1: 0, p2: 0, p3: 0, smoke: 0, loaded: false };
}

function statsFromYamlContent(content) {
  const stats = emptyYamlStats();
  const tasks = parseYamlTasks(content || '');
  stats.total = tasks.length;
  tasks.forEach(task => {
    const p = (task.priority || 'P2').toLowerCase();
    if (Object.prototype.hasOwnProperty.call(stats, p)) stats[p] += 1;
    else stats.p2 += 1;
    if (task.smoke) stats.smoke += 1;
  });
  stats.loaded = true;
  return stats;
}

function normalizeYamlStats(raw) {
  const stats = emptyYamlStats();
  const source = raw || {};
  ['total', 'p0', 'p1', 'p2', 'p3', 'smoke'].forEach(key => {
    stats[key] = Number(source[key] || 0);
  });
  stats.loaded = source.loaded !== false;
  if (source.error) stats.error = String(source.error);
  return stats;
}

function yamlStatsForFile(mod, file) {
  return yamlStatsCache[yamlStatsKey(mod, file)] || emptyYamlStats();
}

function mergeYamlStats(statsList) {
  const merged = emptyYamlStats();
  merged.loaded = statsList.some(item => item.loaded);
  statsList.forEach(item => {
    merged.total += item.total || 0;
    merged.p0 += item.p0 || 0;
    merged.p1 += item.p1 || 0;
    merged.p2 += item.p2 || 0;
    merged.p3 += item.p3 || 0;
    merged.smoke += item.smoke || 0;
  });
  return merged;
}

function prioritySummaryHtml(stats, compact=false) {
  if (!stats || !stats.loaded) return `<span class="task-ext" title="打开模块后加载等级统计">等级待加载</span>`;
  const badges = [];
  [['P0', stats.p0], ['P1', stats.p1], ['P2', stats.p2], ['P3', stats.p3]].forEach(([p, count]) => {
    if (!count) return;
    if (compact && p === 'P2' && !stats.p0 && !stats.p1 && !stats.p3 && !stats.smoke) return;
    badges.push(`<span class="priority-badge ${p.toLowerCase()}">${compact && count === 1 ? p : `${p} ${count}`}</span>`);
  });
  if (stats.smoke) badges.push(`<span class="smoke-badge">冒烟 ${stats.smoke}</span>`);
  if (badges.length) return badges.join('');
  if (compact && stats.total) return `<span class="task-ext" title="普通优先级用例">${stats.total} 用例</span>`;
  return '<span class="task-ext">无用例</span>';
}

function prioritySummaryText(stats, compact=false) {
  if (!stats || !stats.loaded) return '等级待加载';
  const parts = [];
  [['P0', stats.p0], ['P1', stats.p1], ['P2', stats.p2], ['P3', stats.p3]].forEach(([p, count]) => {
    if (!count) return;
    if (compact && p === 'P2' && !stats.p0 && !stats.p1 && !stats.p3 && !stats.smoke) return;
    parts.push(compact && count === 1 ? p : `${p} ${count}`);
  });
  if (stats.smoke) parts.push(`冒烟 ${stats.smoke}`);
  if (parts.length) return parts.join(' · ');
  if (compact && stats.total) return `${stats.total} 用例`;
  return '无用例';
}

function moduleStatsLoadedCount() {
  return Object.values(yamlStatsCache).filter(item => item && item.loaded).length;
}

async function loadYamlStatsForModule(mod, {refresh=false}={}) {
  const files = modules[mod] || [];
  const pending = files.filter(file => refresh || !yamlStatsCache[yamlStatsKey(mod, file)]);
  if (!pending.length) return;
  try {
    const data = await apiRequest(`/yaml-stats?module=${encodeURIComponent(mod)}`);
    const moduleStats = ((data && data.stats) || {})[mod] || {};
    pending.forEach(file => {
      yamlStatsCache[yamlStatsKey(mod, file)] = normalizeYamlStats(moduleStats[file]);
    });
  } catch(e) {
    pending.forEach(file => {
      yamlStatsCache[yamlStatsKey(mod, file)] = {...emptyYamlStats(), loaded: true, error: e.message || String(e)};
    });
  }
}

async function loadAllYamlStats({refresh=false}={}) {
  const moduleNames = Object.keys(modules);
  const needsLoad = refresh || moduleNames.some(mod => {
    const files = modules[mod] || [];
    return files.some(file => !yamlStatsCache[yamlStatsKey(mod, file)]);
  });
  if (!needsLoad) return;
  try {
    const data = await apiRequest('/yaml-stats');
    const allStats = (data && data.stats) || {};
    moduleNames.forEach(mod => {
      const moduleStats = allStats[mod] || {};
      (modules[mod] || []).forEach(file => {
        yamlStatsCache[yamlStatsKey(mod, file)] = normalizeYamlStats(moduleStats[file]);
      });
    });
  } catch (e) {
    moduleNames.forEach(mod => {
      (modules[mod] || []).forEach(file => {
        yamlStatsCache[yamlStatsKey(mod, file)] = {...emptyYamlStats(), loaded: true, error: e.message || String(e)};
      });
    });
  }
}

async function refreshModuleDirectoryStats(mod, {refresh=false}={}) {
  await loadYamlStatsForModule(mod, {refresh});
  if (currentModule !== mod || hasOpenEditor()) return;
  const area = document.getElementById('editor-area');
  if (area && area.querySelector('.module-directory')) {
    area.innerHTML = moduleDirectoryHtml(mod);
  }
  renderModules();
}

async function warmupYamlStats() {
  if (yamlStatsWarmupStarted) return;
  yamlStatsWarmupStarted = true;
  await loadAllYamlStats().catch(() => {});
  renderModules();
  if (currentModule && !hasOpenEditor()) {
    const area = document.getElementById('editor-area');
    if (area && area.querySelector('.module-directory')) area.innerHTML = moduleDirectoryHtml(currentModule);
  }
}

function modulePriorityFilterLabel(filter) {
  return {
    all: '全部',
    p0: '只看 P0',
    p1: '只看 P1',
    hot: 'P0/P1',
    smoke: '冒烟',
  }[filter] || '全部';
}

function yamlStatsMatchesFilter(stats, filter) {
  if (!filter || filter === 'all') return true;
  if (!stats || !stats.loaded) return true;
  if (filter === 'p0') return (stats.p0 || 0) > 0;
  if (filter === 'p1') return (stats.p1 || 0) > 0;
  if (filter === 'hot') return (stats.p0 || 0) + (stats.p1 || 0) > 0;
  if (filter === 'smoke') return (stats.smoke || 0) > 0;
  return true;
}

function yamlStatsRank(stats) {
  if (!stats || !stats.loaded) return 0;
  return (stats.p0 || 0) * 1000 + (stats.p1 || 0) * 100 + (stats.smoke || 0) * 20 + (stats.p2 || 0);
}

function setModulePriorityFilter(filter) {
  modulePriorityFilter = filter || 'all';
  resetModuleDirectoryPage();
  if (currentModule && modules[currentModule] && !hasOpenEditor()) {
    const area = document.getElementById('editor-area');
    if (area && area.querySelector('.module-directory')) area.innerHTML = moduleDirectoryHtml(currentModule);
  }
}

function taskNamesInFile(content) {
  return parseYamlTasks(content).map(item => item.name);
}

function yamlDisplayName(file) {
  const raw = String(file || '').trim();
  const base = raw.replace(/\.(ya?ml)$/i, '').replace(/^\._/, '').replace(/^\.+/, '').trim();
  return base || '未命名 YAML';
}

function fillModuleSelect(select, placeholder, selectedValue='', appPackage='') {
  if (!select) return;
  const previous = selectedValue || select.value || '';
  select.innerHTML = `<option value="">${placeholder}</option>`;
  const app = appPackage ? taskApps.find(item => item.package === appPackage && item.enabled !== false && item.historical_only !== true) : null;
  const allowed = appPackage ? new Set(app?.modules || []) : null;
  const available = Object.keys(modules).filter(mod => !isAssetHistoryModule(mod) && (!allowed || allowed.has(mod))).sort((a, b) => a.localeCompare(b, 'zh-CN'));
  available.forEach(mod => {
    const opt = document.createElement('option');
    opt.value = mod;
    opt.textContent = appPackage ? mod : (moduleApp(mod) ? `${mod} / ${moduleApp(mod).name || moduleApp(mod).package}` : mod);
    select.appendChild(opt);
  });
  if (previous && available.includes(previous)) {
    select.value = previous;
  } else if (available.length === 1) {
    select.value = available[0];
  }
}

function preferredYamlAppPackage() {
  const current = moduleApp(currentModule)?.package || '';
  const filtered = document.getElementById('asset-app-filter')?.value || document.getElementById('app-filter')?.value || '';
  const enabled = taskApps.filter(app => app.package && app.enabled !== false && app.historical_only !== true);
  return enabled.some(app => app.package === current) ? current : (enabled.some(app => app.package === filtered) ? filtered : (enabled[0]?.package || ''));
}

function fillYamlAppSelect(select, selectedPackage='') {
  if (!select) return '';
  const enabled = taskApps.filter(app => app.package && app.enabled !== false && app.historical_only !== true);
  const selected = enabled.some(app => app.package === selectedPackage) ? selectedPackage : preferredYamlAppPackage();
  select.innerHTML = '<option value="">选择所属应用</option>' + enabled.map(app => `<option value="${escapeHtml(app.package)}">${escapeHtml(app.name || app.package)} / ${escapeHtml(app.package)}</option>`).join('');
  select.value = selected;
  return selected;
}

function updateYamlModuleSelect(kind) {
  const appPackage = document.getElementById(`${kind}-app`)?.value || '';
  fillModuleSelect(document.getElementById(`${kind}-module`), kind === 'upload' ? '选择目标模块' : '选择所属模块', '', appPackage);
}

function manageYamlPickerModules(modalId) {
  closeModal(modalId);
  showTaskApps();
}

function renderModuleSelects() {
  const preferredApp = preferredYamlAppPackage();
  const newApp = fillYamlAppSelect(document.getElementById('new-task-app'), preferredApp);
  const uploadApp = fillYamlAppSelect(document.getElementById('upload-app'), preferredApp);
  fillModuleSelect(document.getElementById('new-task-module'), '选择所属模块', currentModule || '', newApp);
  fillModuleSelect(document.getElementById('upload-module'), '选择目标模块', currentModule || '', uploadApp);
  fillModuleSelect(document.getElementById('generate-module'), '选择目标模块', currentModule || '');
}

function renderModules() {
  const list = document.getElementById('module-list');
  const moduleLoadError = AppState.errors.modules;
  const emptyMessage = moduleLoadError
    ? '<div style="padding:16px;color:var(--text2);font-family:var(--mono);font-size:12px;">模块读取失败。<button class="btn-sm" onclick="loadModules({force:true})">重试</button></div>'
    : '<div style="padding:16px;color:var(--text2);font-family:var(--mono);font-size:12px;">没有匹配的 YAML 文件</div>';
  const keyword = (document.getElementById('task-search')?.value || '').trim().toLowerCase();
  const appFilter = document.getElementById('app-filter')?.value || '';
  const selectedApp = taskApps.find(app => app.package === appFilter);
  const allowedModules = selectedApp ? new Set(selectedApp.modules || []) : null;
  renderAppFilter();
  renderModuleSelects();
  document.querySelectorAll('.library-view-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.libraryView === libraryView);
  });
  list.innerHTML = '';

  if (libraryView !== 'module') {
    let rows = moduleFileRows();
    if (allowedModules) rows = rows.filter(row => allowedModules.has(row.mod));
    if (libraryView === 'recent') rows = rows.filter(row => row.time > 0).sort((a, b) => b.time - a.time).slice(0, 40);
    if (libraryView === 'failed') rows = rows.filter(row => row.job.status === 'failed').sort((a, b) => b.time - a.time).slice(0, 60);
    if (libraryView === 'baseline') rows = rows.filter(row => ['baseline', 'active'].includes(row.meta.status || '')).sort((a, b) => a.mod.localeCompare(b.mod, 'zh-CN'));
    if (keyword) {
      rows = rows.filter(row => `${row.mod}/${row.file}/${lifecycleText(row.meta.status)}`.toLowerCase().includes(keyword));
    }
    if (!rows.length) {
      list.innerHTML = emptyMessage;
      if (activeWorkflow === 'assets' && !hasOpenEditor() && !document.querySelector('.knowledge-manager')) showAssetsCenter();
      return;
    }
    list.innerHTML = rows.map(row => `
      <div class="task-item ${currentFile===row.file&&currentModule===row.mod?'active':''}" onclick="openFile(${jsArg(row.mod)},${jsArg(row.file)})">
        <input class="task-check" type="checkbox" ${selectedFiles.has(fileKey(row.mod, row.file)) ? 'checked' : ''} onclick="event.stopPropagation();toggleFileSelected(${jsArg(row.mod)},${jsArg(row.file)},this.checked)">
        <span class="task-status ${(row.job.status || '')}" title="最近执行：${jobStatusText(row.job.status || '')}"></span>
        <span class="task-name" title="${escapeHtml(row.mod + '/' + row.file)}">${escapeHtml(yamlDisplayName(row.file))}</span>
        ${sonicBadgeHtml(row.mod, row.file)}
        <span class="task-ext">${escapeHtml(row.mod)}</span>
      </div>
    `).join('');
    if (activeWorkflow === 'assets' && !hasOpenEditor()) showAssetsCenter();
    return;
  }

  Object.entries(modules).forEach(([mod, files]) => {
    if (isAssetHistoryModule(mod)) return;
    if (allowedModules && !allowedModules.has(mod)) return;
    const visibleFiles = keyword
      ? files.filter(f => {
          const meta = fileMeta(mod, f);
          return `${mod}/${f}/${lifecycleText(meta.status)}`.toLowerCase().includes(keyword);
        })
      : files;
    if (keyword && visibleFiles.length === 0) return;
    const isOpen = mod === currentModule;
    const div = document.createElement('div');
    div.className = `module-item ${(isOpen || keyword) ? 'open active' : ''}`;
    div.innerHTML = `
      <div class="module-header" onclick="toggleModule(${jsArg(mod)}, this)">
        <span class="module-icon">📁</span>
        <span class="module-name">${mod}</span>
        ${moduleApp(mod) ? `<span class="task-ext" title="${moduleApp(mod).package}">${escapeHtml(moduleApp(mod).name || moduleApp(mod).package)}</span>` : ''}
        <span class="task-ext" title="模块用例等级统计">${escapeHtml(prioritySummaryText(mergeYamlStats(files.map(file => yamlStatsForFile(mod, file)))) )}</span>
        <span class="module-count">${visibleFiles.length}/${files.length}</span>
        <span class="module-arrow">▶</span>
      </div>
      <div class="task-list">
        ${visibleFiles.map(f => `
          <div class="task-item ${currentFile===f&&currentModule===mod?'active':''}" onclick="openFile(${jsArg(mod)},${jsArg(f)})">
            <input class="task-check" type="checkbox" ${selectedFiles.has(fileKey(mod, f)) ? 'checked' : ''} onclick="event.stopPropagation();toggleFileSelected(${jsArg(mod)},${jsArg(f)},this.checked)">
            <span class="task-status ${(latestJobForFile(mod, f)?.status || '')}" title="最近执行：${jobStatusText(latestJobForFile(mod, f)?.status || '')}"></span>
            <span class="task-name" title="${escapeHtml(f)}">${escapeHtml(yamlDisplayName(f))}</span>
            ${sonicBadgeHtml(mod, f)}
            <span class="task-ext" title="用例等级统计">${escapeHtml(prioritySummaryText(yamlStatsForFile(mod, f), true))}</span>
            <span class="task-ext">${lifecycleText(fileMeta(mod, f).status)}</span>
            <span class="task-ext">${f.endsWith('.yml') ? 'yml' : 'yaml'}</span>
            <span class="task-del" onclick="event.stopPropagation();deleteFile(${jsArg(mod)},${jsArg(f)})">✕</span>
          </div>
        `).join('')}
      </div>
    `;
    list.appendChild(div);
  });
  const historyRows = Object.entries(modules)
    .filter(([mod]) => isAssetHistoryModule(mod))
    .filter(([mod]) => !allowedModules || allowedModules.has(mod))
    .flatMap(([mod, files]) => files
      .filter(file => !keyword || `${mod}/${file}/${lifecycleText(fileMeta(mod, file).status)}`.toLowerCase().includes(keyword))
      .map(file => ({ mod, file })));
  if (historyRows.length) {
    const div = document.createElement('div');
    div.className = `module-item module-history-group ${historyRows.some(row => currentModule === row.mod) || keyword ? 'open active' : ''}`;
    div.innerHTML = `
      <div class="module-header" onclick="this.parentElement.classList.toggle('open')">
        <span class="module-icon">🧰</span>
        <span class="module-name">AI 生成/修复历史</span>
        <span class="module-count">${historyRows.length}</span>
        <span class="module-arrow">▶</span>
      </div>
      <div class="task-list">
        ${historyRows.map(({mod, file}) => `
          <div class="task-item ${currentFile===file&&currentModule===mod?'active':''}" onclick="openFile(${jsArg(mod)},${jsArg(file)})">
            <input class="task-check" type="checkbox" ${selectedFiles.has(fileKey(mod, file)) ? 'checked' : ''} onclick="event.stopPropagation();toggleFileSelected(${jsArg(mod)},${jsArg(file)},this.checked)">
            <span class="task-status ${(latestJobForFile(mod, file)?.status || '')}" title="最近执行：${jobStatusText(latestJobForFile(mod, file)?.status || '')}"></span>
            <span class="task-name" title="${escapeHtml(mod + '/' + file)}">${escapeHtml(yamlDisplayName(file))}</span>
            <span class="task-ext" title="系统自动生成的记录">${escapeHtml(mod.replace(/^AI_Agent_/i, '') || '缓存')}</span>
          </div>
        `).join('')}
      </div>
    `;
    list.appendChild(div);
  }
  if (!list.innerHTML) {
    list.innerHTML = emptyMessage;
  }
  if (activeWorkflow === 'assets' && !hasOpenEditor() && !document.querySelector('.knowledge-manager')) showAssetsCenter();
}

function toggleModule(mod, el) {
  const item = el.parentElement;
  if (currentModule === mod && !currentFile && item.classList.contains('open')) {
    currentModule = null;
    currentFile = null;
    item.classList.remove('open', 'active');
    resetYamlToolbarForDirectory();
    showWorkflowGuide(activeWorkflow);
    document.getElementById('toolbar-path').innerHTML = '<span>📁</span> 选择左侧文件开始编辑';
    document.getElementById('toolbar-help').textContent = WORKFLOW_SECTIONS[activeWorkflow]?.help || '从用例资产选择 YAML，或先用需求/设计稿生成可执行用例。';
    document.getElementById('file-info').textContent = '就绪';
    renderModules();
    return;
  }
  showModuleDirectory(mod);
}

function fileKey(mod, file) {
  return `${mod}::${file}`;
}

function toggleFileSelected(mod, file, checked) {
  const key = fileKey(mod, file);
  if (checked) selectedFiles.add(key);
  else selectedFiles.delete(key);
  const statusSelect = document.getElementById('file-status-select');
  if (statusSelect && selectedFiles.size > 0) {
    statusSelect.title = `批量标记 ${selectedFiles.size} 个已选 YAML`;
    statusSelect.value = '';
  }
  document.getElementById('file-info').textContent = selectedFiles.size ? `已选择 ${selectedFiles.size} 个文件，可批量标记状态` : '就绪';
}

function selectCurrentModuleFiles() {
  if (!currentModule || !modules[currentModule]) {
    guideToYamlAssets('请先在“用例资产”选择一个业务模块，再全选模块文件');
    return;
  }
  modules[currentModule].forEach(file => selectedFiles.add(fileKey(currentModule, file)));
  const statusSelect = document.getElementById('file-status-select');
  if (statusSelect) {
    statusSelect.title = `批量标记 ${selectedFiles.size} 个已选 YAML`;
    statusSelect.value = '';
  }
  renderModules();
  document.getElementById('file-info').textContent = `已选择 ${modules[currentModule].length} 个文件，可批量标记状态`;
  showToast(`已选择 ${modules[currentModule].length} 个文件`, 'success');
}

function clearSelectedFiles() {
  selectedFiles.clear();
  const statusSelect = document.getElementById('file-status-select');
  if (statusSelect && currentModule && currentFile) {
    statusSelect.value = fileMeta(currentModule, currentFile).status || 'draft';
    statusSelect.title = '用例状态';
  }
  renderModules();
  document.getElementById('file-info').textContent = currentModule && currentFile ? `${currentModule}/${currentFile}` : '就绪';
  showToast('已清空选择', 'success');
}

function moduleOptionsHtml(selected='') {
  return Object.keys(modules).sort().map(mod => `<option value="${escapeHtml(mod)}" ${mod === selected ? 'selected' : ''}>${escapeHtml(mod)}</option>`).join('');
}

function setManagementToolbar(title, help, icon = '⚙') {
  resetYamlToolbarForManager();
  const path = document.getElementById('toolbar-path');
  if (path) path.innerHTML = `<span>${escapeHtml(icon)}</span> ${escapeHtml(title)}`;
  const helpNode = document.getElementById('toolbar-help');
  if (helpNode) helpNode.textContent = help;
  const info = document.getElementById('file-info');
  if (info) info.textContent = title;
  if (typeof updateToolbarState === 'function') updateToolbarState(title);
}

function openTaskAppEditor(packageName = '', step = 0) {
  showTaskApps();
  if (packageName) editTaskApp(packageName, step);
  else {
    clearTaskAppForm();
    if (typeof FormSteps !== 'undefined') FormSteps.goTo(step);
    setTaskAppEditorContext({mode: 'create', step});
    document.getElementById('task-app-name')?.focus();
  }
}

function setTaskAppEditorContext({mode = 'browse', app = null, step = 0} = {}) {
  const title = document.getElementById('task-app-modal-title');
  const context = document.getElementById('task-app-edit-context');
  if (!title || !context) return;
  const stepNames = ['基本信息', '设备连接', '群通知', '关联模块'];
  const appName = app ? String(app.name || app.package || '未命名应用') : '';
  if (mode === 'create') {
    title.textContent = '新增应用';
    context.textContent = '正在新建应用。请先填写中文名、包名和业务线，再继续绑定设备、通知及模块。';
  } else if (mode === 'assign') {
    title.textContent = app ? `分配模块 · ${appName}` : '分配未归属模块';
    context.textContent = app
      ? `当前归入：${appName}（${app.package || '-'}）。这里只显示尚未归属的业务模块。`
      : '先选择目标应用，再勾选尚未归属的业务模块；未选择目标时不能保存。';
  } else if (mode === 'edit' && app) {
    title.textContent = `编辑应用 · ${appName}`;
    context.textContent = `当前编辑：${appName}（${app.package || '-'}） · ${stepNames[Number(step)] || stepNames[0]}。保存会更新该应用配置。`;
  } else {
    title.textContent = '应用配置';
    context.textContent = '请选择要编辑的应用，或新建应用。';
  }
}

function nextTaskAppStep() {
  if (typeof FormSteps === 'undefined') return;
  if (FormSteps.currentStep === 0 && !validateTaskAppBasicInfo()) return;
  FormSteps.next();
}

function validateTaskAppBasicInfo() {
  const name = document.getElementById('task-app-name')?.value.trim() || '';
  const packageName = document.getElementById('task-app-package')?.value.trim() || '';
  if (!name || !packageName) {
    showToast('请先填写应用中文名和包名', 'error');
    document.getElementById(!name ? 'task-app-name' : 'task-app-package')?.focus();
    return false;
  }
  const iosBundle = document.getElementById('task-app-ios-bundle')?.value.trim() || '';
  if (iosBundle && !/^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$/.test(iosBundle)) {
    showToast('请填写有效的 iOS Bundle ID，例如 com.example.app', 'error');
    document.getElementById('task-app-ios-bundle')?.focus();
    return false;
  }
  try {
    readTaskAppBusinessLines();
    return true;
  } catch (error) {
    showToast(error.message || '请检查业务线配置', 'error');
    return false;
  }
}

function goToTaskAppStep(step) {
  if (typeof FormSteps === 'undefined') return;
  if (step > 0 && !validateTaskAppBasicInfo()) return;
  FormSteps.goTo(step);
}

function openUnassignedTaskAppModules() {
  showTaskApps();
  taskAppModuleAssignmentMode = true;
  taskAppModuleAssignmentPackage = '';
  clearTaskAppForm();
  if (typeof FormSteps !== 'undefined') FormSteps.goTo(3);
  const only = document.getElementById('task-app-module-unassigned');
  if (only) only.checked = true;
  filterTaskAppModules(document.getElementById('task-app-module-search')?.value || '', true);
  renderTaskAppModuleOwnerGuide();
  setTaskAppEditorContext({mode: 'assign'});
}

function selectTaskAppModuleOwner(packageName) {
  taskAppModuleAssignmentMode = true;
  taskAppModuleAssignmentPackage = String(packageName || '');
  editTaskApp(taskAppModuleAssignmentPackage, 3);
  const only = document.getElementById('task-app-module-unassigned');
  if (only) only.checked = true;
  filterTaskAppModules(document.getElementById('task-app-module-search')?.value || '', true);
  renderTaskAppModuleOwnerGuide();
}

function renderTaskAppModuleOwnerGuide() {
  const guide = document.getElementById('task-app-module-owner-guide');
  const submit = document.querySelector('#modal-task-apps .step-submit-btn');
  if (!guide) return;
  if (!taskAppModuleAssignmentMode) {
    guide.style.display = 'none';
    if (submit) {
      submit.disabled = false;
      submit.textContent = '保存分组';
    }
    return;
  }
  const active = taskApps.find(app => app.package === taskAppModuleAssignmentPackage);
  guide.style.display = 'block';
  guide.innerHTML = `<strong>${active ? `当前归入：${escapeHtml(active.name || active.package)}` : '先选择归属应用'}</strong><br>
    ${active ? '勾选下方模块后保存；已有模块归属会保留。' : '未选择应用时不会保存，避免把模块归到错误产品。'}
    <div class="task-app-owner-actions">${taskApps.map(app => `<button type="button" class="btn-sm ${app.package === taskAppModuleAssignmentPackage ? 'primary' : ''}" onclick="selectTaskAppModuleOwner(${jsArg(app.package || '')})">${escapeHtml(app.name || app.package)}</button>`).join('')}</div>`;
  if (submit) {
    submit.disabled = !active;
    submit.textContent = active ? `保存到${active.name || active.package}` : '先选择应用';
  }
}

function taskAppCatalogPageState() {
  const stateKnown = typeof AppState !== 'undefined'
    && Object.prototype.hasOwnProperty.call(AppState.loaded || {}, 'taskApps');
  const loaded = stateKnown ? Boolean(AppState.loaded.taskApps) : true;
  const error = stateKnown ? AppState.errors?.taskApps : null;
  return {
    loaded,
    error,
    loading: !loaded && !error,
    unavailable: !loaded,
  };
}

function taskAppCatalogNoticeHtml(catalog) {
  if (catalog.loading) {
    return '<div class="job-empty">正在加载应用配置，请稍候...</div>';
  }
  if (catalog.error && !catalog.loaded) {
    return `<div class="job-empty">应用配置加载失败：${escapeHtml(catalog.error.message || catalog.error)} <button class="btn-sm" onclick="reloadTaskAppCatalog()">重新加载</button></div>`;
  }
  if (catalog.error) {
    return `<div class="agent-risk show">刷新失败，当前继续展示上次成功加载的数据：${escapeHtml(catalog.error.message || catalog.error)} <button class="btn-sm" onclick="reloadTaskAppCatalog()">重试</button></div>`;
  }
  return '';
}

function showAppConfigCenter() {
  const area = document.getElementById('editor-area');
  if (!area) return;
  activeWorkspaceMode = 'app-config';
  setManagementToolbar('应用配置', '应用配置统一维护包名、模块归属、Sonic 项目和群通知目标。', '📱');
  const catalog = taskAppCatalogPageState();
  const businessModules = taskAppBusinessModuleNames();
  const businessModuleSet = new Set(businessModules);
  const assignedModules = new Set(taskApps.flatMap(app => app.modules || []).filter(moduleName => businessModuleSet.has(moduleName)));
  const totalModules = businessModules.length;
  const unassignedModules = Math.max(0, totalModules - assignedModules.size);
  area.className = 'editor-area';
  area.innerHTML = `<div class="review-page config-management-page">
    <div class="review-head">
      <div><div class="workflow-kicker">应用与测试资源归属</div><h2>应用配置</h2><p>先维护应用，再把用例模块、Sonic 项目和通知机器人归到对应应用。</p></div>
      <div class="review-actions"><button class="btn-sm" ${catalog.unavailable ? 'disabled' : ''} onclick="openUnassignedTaskAppModules()">查看未归属模块</button><button class="btn-sm primary" ${catalog.unavailable ? 'disabled' : ''} onclick="openTaskAppEditor()">新增应用</button></div>
    </div>
    <div class="review-stats">
      <div class="review-stat"><strong>${catalog.unavailable ? '—' : `${taskApps.length} 个`}</strong><span>应用</span></div>
      <div class="review-stat"><strong>${catalog.unavailable ? '—' : `${assignedModules.size} / ${totalModules} 个`}</strong><span>已归属模块</span></div>
      <div class="review-stat"><strong>${catalog.unavailable ? '—' : `${unassignedModules} 个`}</strong><span>未归属模块</span></div>
      <div class="review-stat"><strong>${catalog.unavailable ? '—' : taskApps.filter(app => app.sonic_project_id || app.sonic_project_name).length}</strong><span>已绑定 Sonic</span></div>
      <div class="review-stat"><strong>${catalog.unavailable ? '—' : taskApps.filter(taskAppFeishuReady).length}</strong><span>可发送通知</span></div>
    </div>
    <div class="management-list">
      ${catalog.unavailable
        ? taskAppCatalogNoticeHtml(catalog)
        : `${taskAppCatalogNoticeHtml(catalog)}${taskApps.length ? taskApps.map(app => `<div class="management-row">
        <div class="management-row-main"><strong>${escapeHtml(app.name || app.package)}</strong><span>${escapeHtml(app.package || '-')}</span><small>${escapeHtml((app.modules || []).join('、') || '尚未绑定用例模块')}</small></div>
        <div class="management-row-meta"><span>${app.enabled === false ? '已停用 · 不用于新建测试' : '已启用'}</span><span>${escapeHtml(app.sonic_project_name || app.sonic_project_id || 'Sonic 未绑定')}</span><span>${escapeHtml(taskAppFeishuLabel(app))}</span></div>
        <button class="btn-sm" onclick="openTaskAppEditor(${jsArg(app.package || '')})">编辑</button>
      </div>`).join('') : '<div class="job-empty">暂无应用配置。先新增应用，再关联用例模块。</div>'}`}
    </div>
  </div>`;
}

async function reloadTaskAppCatalog() {
  await loadModules({force: true});
  if (activeWorkflow === 'app_config') showAppConfigCenter();
  if (activeWorkflow === 'feishu_config') showFeishuConfigCenter();
  if (activeWorkflow === 'sonic_config') showSonicConfigCenter();
}

function showFeishuConfigCenter() {
  const area = document.getElementById('editor-area');
  if (!area) return;
  activeWorkspaceMode = 'feishu-config';
  setManagementToolbar('群通知', '按应用检查通知目标，缺陷草稿只有人工确认后才会发送。', '💬');
  const catalog = taskAppCatalogPageState();
  const configured = catalog.loaded ? taskApps.filter(taskAppFeishuReady) : [];
  area.className = 'editor-area';
  area.innerHTML = `<div class="review-page config-management-page">
    <div class="review-head"><div><div class="workflow-kicker">群通知 · 应用级通知配置</div><h2>群通知</h2><p>每个应用独立选择通知群，避免不同产品的执行结果和缺陷发送到错误群聊。</p></div><div class="review-actions"><button class="btn-sm primary" ${catalog.unavailable ? 'disabled' : ''} onclick="openTaskAppEditor(${jsArg(taskApps[0]?.package || '')}, ${taskApps.length ? 2 : 0})">维护通知配置</button><button class="btn-sm" onclick="activateWorkflow('bug_drafts')">查看缺陷草稿</button></div></div>
    <div class="review-stats"><div class="review-stat"><strong>${catalog.unavailable ? '—' : `${configured.length}/${taskApps.length}`}</strong><span>通知可用应用</span></div><div class="review-stat"><strong>${feishuDrafts.filter(d => String(d.status || '').toUpperCase() === 'DRAFT').length}</strong><span>待确认草稿</span></div></div>
    <div class="management-list">
      ${catalog.unavailable ? taskAppCatalogNoticeHtml(catalog) : `${taskAppCatalogNoticeHtml(catalog)}${taskApps.length ? taskApps.map(app => {
        const ready = taskAppFeishuReady(app);
        return `<div class="management-row"><div class="management-row-main"><strong>${escapeHtml(app.name || app.package)}</strong><span>${escapeHtml(app.package || '-')}</span><small>${ready ? '执行报告和缺陷草稿可按此应用路由' : '请先配置机器人 Webhook 或默认群'}</small></div><span class="status-pill ${ready ? 'success' : 'warn'}">${escapeHtml(taskAppFeishuLabel(app).replace('飞书：', ''))}</span><button class="btn-sm" onclick="openTaskAppEditor(${jsArg(app.package || '')}, 2)">配置</button></div>`;
      }).join('') : '<div class="job-empty">暂无应用。新增应用后才能配置对应通知群。</div>'}`}
    </div>
  </div>`;
}

function refreshSonicRunnerDevices() {
  if (AppState.loading.sonicRunners) return AppState.loading.sonicRunners;
  AppState.errors.sonicRunners = null;
  const request = loadRunnerDevices({force: true, quiet: true})
    .catch(error => {
      AppState.errors.sonicRunners = error?.message || '设备读取失败';
    })
    .finally(() => {
      if (AppState.loading.sonicRunners === request) delete AppState.loading.sonicRunners;
      if (activeWorkflow === 'sonic_config') showSonicConfigCenter();
    });
  AppState.loading.sonicRunners = request;
  if (activeWorkflow === 'sonic_config') showSonicConfigCenter();
  return request;
}

function showSonicConfigCenter() {
  const area = document.getElementById('editor-area');
  if (!area) return;
  activeWorkspaceMode = 'sonic-config';
  setManagementToolbar('执行环境', '查看 Runner、设备和 Sonic 绑定；深度扫描只在手工点击时执行。', '🔗');
  const catalog = taskAppCatalogPageState();
  const onlineDevices = Array.isArray(runnerDevices) ? runnerDevices.filter(device => device.online !== false) : [];
  const runnerStatus = AppState.loading.sonicRunners
    ? {count: '…', label: '正在加载在线设备'}
    : AppState.errors.sonicRunners
      ? {count: '—', label: '设备读取失败，请刷新状态'}
      : AppState.loaded.runners
        ? {count: onlineDevices.length, label: '在线设备'}
        : {count: '—', label: '在线设备尚未加载'};
  const sonicBound = catalog.loaded ? taskApps.filter(app => app.sonic_project_id || app.sonic_project_name || app.sonic_suite_id || app.sonic_suite_name) : [];
  area.className = 'editor-area';
  area.innerHTML = `<div class="review-page config-management-page">
    <div class="review-head"><div><div class="workflow-kicker">执行环境 · Runner / 设备 / Sonic</div><h2>执行环境</h2><p>先确认设备在线和应用绑定，再执行用例。进入本页不会自动扫描或修改 Sonic 数据。</p></div><div class="review-actions"><button class="btn-sm" onclick="showPreflightDashboard()">快速体检</button><button class="btn-sm" onclick="showPreflightDashboard(true)">深度体检</button><button class="btn-sm primary" onclick="scanLegacySonicCases('all')">扫描旧/重复步骤</button></div></div>
    <div class="review-stats"><div class="review-stat"><strong>${runnerStatus.count}</strong><span>${runnerStatus.label}</span></div><div class="review-stat"><strong>${catalog.unavailable ? '—' : `${sonicBound.length}/${taskApps.length}`}</strong><span>已绑定 Sonic 应用</span></div></div>
    <div class="management-list">
      ${catalog.unavailable ? taskAppCatalogNoticeHtml(catalog) : `${taskAppCatalogNoticeHtml(catalog)}${taskApps.length ? taskApps.map(app => `<div class="management-row"><div class="management-row-main"><strong>${escapeHtml(app.name || app.package)}</strong><span>${escapeHtml(app.package || '-')}</span><small>${escapeHtml([app.sonic_project_name || app.sonic_project_id || '项目未绑定', app.sonic_suite_name || app.sonic_suite_id || '测试套未绑定'].join(' · '))}</small></div><button class="btn-sm" onclick="openTaskAppEditor(${jsArg(app.package || '')}, 1)">编辑绑定</button></div>`).join('') : '<div class="job-empty">暂无应用绑定信息。</div>'}`}
    </div>
  </div>`;
}

function feishuDraftStatusText(status) {
  return ({DRAFT: '待确认', SUBMITTED: '已提交', REJECTED: '已拒绝', EXPIRED: '已过期'})[String(status || '').toUpperCase()] || status || '未知';
}

function setFeishuDraftFilter(key, value) {
  if (!['query', 'status'].includes(key)) return;
  feishuDraftFilters[key] = String(value || '');
  if (key !== 'query') {
    showBugDraftCenter({ refresh: false });
    return;
  }
  if (feishuDraftFilterTimer) clearTimeout(feishuDraftFilterTimer);
  feishuDraftFilterTimer = setTimeout(async () => {
    if (activeWorkflow !== 'bug_drafts') return;
    await showBugDraftCenter({ refresh: false });
    const input = document.getElementById('feishu-draft-search');
    input?.focus();
    input?.setSelectionRange(input.value.length, input.value.length);
  }, 180);
}

function bugDraftPreviewText(value, limit = 180) {
  const normalized = String(value || '暂无描述').replace(/\s+/g, ' ').trim();
  return normalized.length > limit ? `${normalized.slice(0, limit)}...` : normalized;
}

function bugDraftBodyHtml(value) {
  const body = String(value || '暂无描述').trim();
  const preview = bugDraftPreviewText(body);
  if (body.replace(/\s+/g, ' ').trim().length <= 180) {
    return `<p class="bug-draft-preview">${escapeHtml(body)}</p>`;
  }
  return `<p class="bug-draft-preview">${escapeHtml(preview)}</p>
    <details class="bug-draft-content"><summary>查看完整草稿</summary><pre>${escapeHtml(body)}</pre></details>`;
}

async function showBugDraftCenter(options = {}) {
  const area = document.getElementById('editor-area');
  if (!area) return;
  const requestWorkflow = activeWorkflow;
  let loadError = '';
  if (options.refresh || !AppState.loaded.feishuDrafts) {
    activeWorkspaceMode = 'bug-drafts';
    setManagementToolbar('缺陷草稿', '复核 Agent 和失败分析生成的缺陷，确认后再发送到对应应用群。', '📝');
    area.className = 'editor-area';
    area.innerHTML = `<div class="review-page bug-draft-page">
      <div class="review-head"><div><div class="workflow-kicker">生成 / 复核 / 提交</div><h2>缺陷草稿</h2><p>草稿不会自动发飞书。请核对应用、现象和报告地址，再人工提交或拒绝。</p></div></div>
      <div class="job-empty"><div class="loading-spinner"></div>正在加载缺陷草稿...</div>
    </div>`;
    try {
      if (!AppState.loading.feishuDrafts) {
        const request = apiRequest('/feishu-drafts?limit=200').then(data => {
          feishuDrafts = Array.isArray(data?.drafts) ? data.drafts : [];
          AppState.loaded.feishuDrafts = true;
          updateNavigationBadges();
          return feishuDrafts;
        });
        AppState.loading.feishuDrafts = request;
        request.then(() => {
          if (AppState.loading.feishuDrafts === request) AppState.loading.feishuDrafts = null;
        }, () => {
          if (AppState.loading.feishuDrafts === request) AppState.loading.feishuDrafts = null;
        });
      }
      await AppState.loading.feishuDrafts;
    } catch (e) {
      loadError = e.message || String(e);
      showToast(`读取缺陷草稿失败：${e.message || e}`, 'error');
    }
  }
  if (activeWorkflow !== 'bug_drafts' || requestWorkflow !== activeWorkflow) return;
  const query = String(feishuDraftFilters.query || '').trim().toLowerCase();
  const rows = feishuDrafts.filter(draft => {
    if (feishuDraftFilters.status !== 'all' && String(draft.status || '').toUpperCase() !== feishuDraftFilters.status) return false;
    return !query || [draft.title, draft.description, draft.appName, draft.appPackage, draft.sourceRunId, draft.sourceJobId].filter(Boolean).join(' ').toLowerCase().includes(query);
  });
  activeWorkspaceMode = 'bug-drafts';
  setManagementToolbar('缺陷草稿', '复核 Agent 和失败分析生成的缺陷，确认后再发送到对应应用群。', '📝');
  area.className = 'editor-area';
  area.innerHTML = `<div class="review-page bug-draft-page">
    <div class="review-head"><div><div class="workflow-kicker">生成 / 复核 / 提交</div><h2>缺陷草稿</h2><p>草稿不会自动发飞书。请核对应用、现象和报告地址，再人工提交或拒绝。</p></div><div class="review-actions"><button class="btn-sm primary" onclick="showBugDraftCenter({refresh:true})">刷新草稿</button><button class="btn-sm" onclick="activateWorkflow('failure_analysis')">从失败任务生成</button></div></div>
    ${loadError ? `<div class="agent-risk show">读取失败，可以重试：${escapeHtml(loadError)}</div>` : ''}
    <div class="management-filter-bar"><input id="feishu-draft-search" type="search" value="${escapeHtml(feishuDraftFilters.query)}" placeholder="搜索标题、应用或执行 ID" oninput="setFeishuDraftFilter('query', this.value)"><select onchange="setFeishuDraftFilter('status', this.value)"><option value="all" ${feishuDraftFilters.status === 'all' ? 'selected' : ''}>全部状态</option><option value="DRAFT" ${feishuDraftFilters.status === 'DRAFT' ? 'selected' : ''}>待确认</option><option value="SUBMITTED" ${feishuDraftFilters.status === 'SUBMITTED' ? 'selected' : ''}>已提交</option><option value="REJECTED" ${feishuDraftFilters.status === 'REJECTED' ? 'selected' : ''}>已拒绝</option></select><span class="management-filter-count">${rows.length}/${feishuDrafts.length} 条</span></div>
    <div class="management-list bug-draft-list">${rows.length ? rows.map(draft => {
      const id = draft.draftId || draft.draft_id || '';
      const pending = String(draft.status || '').toUpperCase() === 'DRAFT';
      const reportUrl = /^https?:\/\//i.test(String(draft.reportUrl || '')) ? draft.reportUrl : '';
      const submitState = feishuDraftSubmitReadiness(draft);
      return `<article class="bug-draft-row"><div class="bug-draft-head"><div><strong>${escapeHtml(draft.title || '未命名缺陷')}</strong><span>${escapeHtml(draft.appName || draft.appPackage || '未关联应用')}</span></div><span class="status-pill ${pending ? 'warn' : (String(draft.status).toUpperCase() === 'SUBMITTED' ? 'success' : '')}">${escapeHtml(feishuDraftStatusText(draft.status))}</span></div>${bugDraftBodyHtml(draft.description || draft.summary || '暂无描述')}<div class="bug-draft-evidence"><span>来源：${escapeHtml(draft.sourceRunId || draft.sourceJobId || '-')}</span>${reportUrl ? `<a class="job-link" href="${escapeHtml(reportUrl)}" target="_blank" rel="noopener">查看执行报告</a>` : ''}<span>${escapeHtml(formatDisplayTime(draft.updatedAt || draft.createdAt) || '-')}</span></div>${pending && !submitState.enabled ? `<div class="agent-risk show">暂不可发送：${escapeHtml(submitState.reason)}。请在失败任务补齐应用归属后重新生成草稿，或先去应用配置核对通知目标。 <button class="btn-sm" onclick="activateWorkflow('app_config')">去应用配置</button></div>` : ''}<div class="review-actions"><button class="btn-sm" onclick="copyText(${jsArg(`${draft.title || ''}\n\n${draft.description || ''}`)}).then(()=>showToast('已复制缺陷内容','success'))">复制</button>${pending ? `<button class="btn-sm danger" onclick="rejectFeishuDraft(${jsArg(id)})">拒绝</button><button class="btn-sm primary" ${submitState.enabled ? '' : 'disabled'} title="${escapeHtml(submitState.enabled ? `发送到 ${submitState.target}` : submitState.reason)}" onclick="submitFeishuDraft(${jsArg(id)})">确认并发送飞书</button>` : ''}</div></article>`;
    }).join('') : '<div class="job-empty">当前筛选下没有缺陷草稿。</div>'}</div>
  </div>`;
}

function feishuDraftSubmitReadiness(draft = {}) {
  const packageName = String(draft.appPackage || draft.app_package || '').trim();
  if (!packageName) return {enabled: false, reason: '未关联平台应用，不能确定通知目标', target: ''};
  const app = (Array.isArray(taskApps) ? taskApps : [])
    .find(item => String(item?.package || '').trim() === packageName);
  if (!app) return {enabled: false, reason: `应用 ${packageName} 不在平台应用配置中`, target: ''};
  const label = taskAppFeishuLabel(app);
  if (!taskAppFeishuReady(app)) {
    return {enabled: false, reason: `应用 ${app.name || packageName} 尚未配置飞书通知目标`, target: ''};
  }
  return {
    enabled: true,
    reason: '',
    target: `${app.name || packageName} · ${label.replace('飞书：', '')}`,
  };
}

async function rejectFeishuDraft(draftId) {
  const reason = prompt('请输入拒绝原因（会保留在审计记录中）', '') || '';
  if (!reason.trim() || !confirm('确认拒绝这条缺陷草稿？拒绝后不会发送飞书。')) return;
  try {
    await apiRequest('/feishu-drafts/reject', {method: 'POST', body: JSON.stringify({draftId, reason})});
    AppState.loaded.feishuDrafts = false;
    await showBugDraftCenter({refresh: true});
    showToast('缺陷草稿已拒绝', 'success');
  } catch (e) {
    showToast(`拒绝失败：${e.message || e}`, 'error');
  }
}

async function submitFeishuDraft(draftId) {
  const draft = feishuDrafts.find(item => (item.draftId || item.draft_id) === draftId);
  if (!draft) return;
  const submitState = feishuDraftSubmitReadiness(draft);
  if (!submitState.enabled) {
    showToast(`暂不可发送：${submitState.reason}`, 'error');
    return;
  }
  if (!confirm(`确认把“${draft.title || '未命名缺陷'}”发送到 ${submitState.target}？`)) return;
  try {
    await apiRequest('/feishu-drafts/submit', {method: 'POST', body: JSON.stringify({draftId})});
    AppState.loaded.feishuDrafts = false;
    await showBugDraftCenter({refresh: true});
    showToast('缺陷已发送飞书', 'success');
  } catch (e) {
    showToast(`发送失败：${e.message || e}`, 'error');
  }
}

function showTaskApps() {
  if (typeof hideToast === 'function') hideToast();
  if (!['app_config', 'feishu_config'].includes(activeWorkflow)) {
    setActiveWorkflow('app_config');
  }
  taskAppModuleAssignmentMode = false;
  taskAppModuleAssignmentPackage = '';
  renderTaskAppModal();
  document.getElementById('modal-task-apps').classList.add('show');
  FormSteps.init('#modal-task-apps');
}

function isTemporaryAgentModule(moduleName = '') {
  const normalized = String(moduleName || '').trim();
  return /^AI[_ ]Agent(?:[_ ]|$)/i.test(normalized) || /^cache$/i.test(normalized);
}

function taskAppBusinessModuleNames() {
  return Object.keys(modules).filter(moduleName => !isTemporaryAgentModule(moduleName)).sort();
}

function renderTaskAppModal() {
  const assignedModules = new Set(taskApps.flatMap(app => app.modules || []));
  document.getElementById('task-app-modules').innerHTML = taskAppBusinessModuleNames().map(mod => `
    <label title="${escapeHtml(mod)}" data-module-search="${escapeHtml(mod.toLowerCase())}" data-unassigned="${assignedModules.has(mod) ? '0' : '1'}">
      <input type="checkbox" class="task-app-module-check" value="${escapeHtml(mod)}">
      <span>${escapeHtml(mod)}</span>
    </label>
  `).join('');
  const search = document.getElementById('task-app-module-search');
  if (search) search.value = '';
  const only = document.getElementById('task-app-module-unassigned');
  if (only) only.checked = false;
  filterTaskAppModules('', false);
  const businessContainer = document.getElementById('task-app-business-lines');
  if (businessContainer && !businessContainer.dataset.ready) {
    renderTaskAppBusinessLineEditor(defaultBusinessLines());
  }
  renderTaskAppList();
  renderTaskAppModuleOwnerGuide();
}

function renderTaskAppBusinessLineEditor(lines = []) {
  const container = document.getElementById('task-app-business-lines');
  if (!container) return;
  taskAppBusinessLineDraft = (Array.isArray(lines) && lines.length ? lines : defaultBusinessLines()).map(item => ({
    id: String(item.id || '').trim(),
    name: String(item.name || '').trim(),
    enabled: item.enabled !== false
  }));
  container.dataset.ready = '1';
  container.innerHTML = taskAppBusinessLineDraft.map((item, index) => `
    <div class="task-app-business-line" data-business-line-id="${escapeHtml(item.id)}">
      <input type="text" class="task-app-business-name" maxlength="20" value="${escapeHtml(item.name)}" placeholder="例如：企业版" aria-label="第 ${index + 1} 个业务线中文名称">
      <label class="task-app-business-toggle">
        <input type="checkbox" class="task-app-business-enabled" ${item.enabled ? 'checked' : ''}>
        <span>${item.enabled ? '启用' : '停用'}</span>
      </label>
      <button type="button" class="btn-sm danger task-app-business-remove" onclick="removeTaskAppBusinessLine(${index})" ${taskAppBusinessLineDraft.length <= 1 ? 'disabled' : ''} title="${taskAppBusinessLineDraft.length <= 1 ? '至少保留一个业务线' : `删除业务线${item.name ? `：${escapeHtml(item.name)}` : ''}`}">删除</button>
    </div>
  `).join('');
  container.querySelectorAll('.task-app-business-enabled').forEach(input => {
    input.addEventListener('change', () => {
      const label = input.closest('label')?.querySelector('span');
      if (label) label.textContent = input.checked ? '启用' : '停用';
    });
  });
}

function addTaskAppBusinessLine() {
  let lines = [];
  try {
    lines = readTaskAppBusinessLines({allowIncomplete: true});
  } catch (_error) {
    lines = taskAppBusinessLineDraft;
  }
  lines.push({id: '', name: '', enabled: true});
  renderTaskAppBusinessLineEditor(lines);
  const inputs = document.querySelectorAll('.task-app-business-name');
  inputs[inputs.length - 1]?.focus();
}

function removeTaskAppBusinessLine(index) {
  const lines = readTaskAppBusinessLines({allowIncomplete: true});
  if (lines.length <= 1) {
    showToast('至少保留一个业务线', 'error');
    return;
  }
  lines.splice(Number(index), 1);
  renderTaskAppBusinessLineEditor(lines);
}

function readTaskAppBusinessLines(options = {}) {
  const rows = Array.from(document.querySelectorAll('#task-app-business-lines .task-app-business-line')).map(row => ({
    id: String(row.dataset.businessLineId || '').trim(),
    name: String(row.querySelector('.task-app-business-name')?.value || '').trim(),
    enabled: Boolean(row.querySelector('.task-app-business-enabled')?.checked)
  }));
  if (options.allowIncomplete) return rows;
  if (!rows.length) throw new Error('至少配置一个业务线');
  if (rows.some(item => !item.name)) throw new Error('请填写业务线中文名称');
  if (rows.some(item => !/[\u3400-\u9fff]/.test(item.name))) throw new Error('业务线名称必须包含中文');
  const names = rows.map(item => item.name.toLocaleLowerCase('zh-Hans-CN'));
  if (new Set(names).size !== names.length) throw new Error('业务线中文名称不能重复');
  if (!rows.some(item => item.enabled)) throw new Error('至少保留一个启用的业务线');
  return rows;
}

async function createTaskAppModule() {
  const input = document.getElementById('task-app-new-module');
  const name = String(input?.value || '').trim();
  if (!name) {
    showToast('请先输入模块名称', 'error');
    input?.focus();
    return;
  }
  if (isTemporaryAgentModule(name)) {
    showToast('该名称属于平台临时目录，请换一个模块名称', 'error');
    input?.focus();
    return;
  }
  const selected = new Set(Array.from(document.querySelectorAll('.task-app-module-check:checked')).map(item => item.value));
  if (!Object.prototype.hasOwnProperty.call(modules, name)) {
    try {
      await apiRequest('/module', {method: 'POST', body: JSON.stringify({name})});
      modules[name] = [];
    } catch (error) {
      showToast(`模块创建失败：${error.message || error}`, 'error');
      return;
    }
  }
  selected.add(name);
  renderTaskAppModal();
  document.querySelectorAll('.task-app-module-check').forEach(item => {
    item.checked = selected.has(item.value);
  });
  filterTaskAppModules('', false);
  if (input) input.value = '';
  document.getElementById('task-app-module-search')?.focus();
  showToast(`模块“${name}”已创建并勾选，保存分组后归入当前应用`, 'success');
}

function filterTaskAppModules(query = '', onlyUnassigned = null) {
  const normalized = String(query || '').trim().toLowerCase();
  const only = onlyUnassigned === null
    ? Boolean(document.getElementById('task-app-module-unassigned')?.checked)
    : Boolean(onlyUnassigned);
  let visible = 0;
  let unassigned = 0;
  document.querySelectorAll('#task-app-modules label').forEach(label => {
    const isUnassigned = label.dataset.unassigned === '1';
    if (isUnassigned) unassigned += 1;
    const matched = (!normalized || String(label.dataset.moduleSearch || '').includes(normalized)) && (!only || isUnassigned);
    label.hidden = !matched;
    if (matched) visible += 1;
  });
  const summary = document.getElementById('task-app-module-summary');
  if (summary) summary.textContent = `显示 ${visible} 个模块；其中 ${unassigned} 个尚未归属应用`;
}

function clearTaskAppForm() {
  document.getElementById('task-app-name').value = '';
  document.getElementById('task-app-package').value = '';
  document.getElementById('task-app-ios-bundle').value = '';
  document.getElementById('task-app-enabled').checked = true;
  document.getElementById('task-app-sonic-project-name').value = '';
  document.getElementById('task-app-sonic-project-id').value = '';
  document.getElementById('task-app-sonic-suite-name').value = '';
  document.getElementById('task-app-sonic-suite-id').value = '';
  document.getElementById('task-app-feishu-webhook').value = '';
  renderTaskAppBusinessLineEditor(defaultBusinessLines());
  document.querySelectorAll('.task-app-module-check').forEach(input => input.checked = false);
  taskAppModuleAssignmentPackage = '';
  renderTaskAppModuleOwnerGuide();
  setTaskAppEditorContext({mode: 'create'});
}

function editTaskApp(packageName, step = 0) {
  const app = taskApps.find(item => item.package === packageName);
  if (!app) return;
  if (typeof hideToast === 'function') hideToast();
  document.getElementById('task-app-name').value = app.name || '';
  document.getElementById('task-app-package').value = app.package || '';
  document.getElementById('task-app-ios-bundle').value = app.platform_mappings?.ios || '';
  document.getElementById('task-app-enabled').checked = app.enabled !== false;
  document.getElementById('task-app-sonic-project-name').value = app.sonic_project_name || '';
  document.getElementById('task-app-sonic-project-id').value = app.sonic_project_id || '';
  document.getElementById('task-app-sonic-suite-name').value = app.sonic_suite_name || '';
  document.getElementById('task-app-sonic-suite-id').value = app.sonic_suite_id || '';
  document.getElementById('task-app-feishu-webhook').value = app.feishu_webhook || '';
  renderTaskAppBusinessLineEditor(
    Array.isArray(app.business_lines) && app.business_lines.length ? app.business_lines : defaultBusinessLines()
  );
  const selected = new Set(app.modules || []);
  document.querySelectorAll('.task-app-module-check').forEach(input => input.checked = selected.has(input.value));
  if (typeof FormSteps !== 'undefined') FormSteps.goTo(step);
  taskAppModuleAssignmentPackage = taskAppModuleAssignmentMode ? packageName : '';
  renderTaskAppModuleOwnerGuide();
  setTaskAppEditorContext({mode: taskAppModuleAssignmentMode ? 'assign' : 'edit', app, step});
  if (step === 3) document.getElementById('task-app-module-search')?.focus();
  else document.getElementById('task-app-name').focus();
}

function taskAppFeishuReady(app = {}) {
  if (typeof app.feishu_ready === 'boolean') return app.feishu_ready;
  return Boolean(app.feishu_webhook);
}

function taskAppFeishuLabel(app) {
  if (!taskAppFeishuReady(app)) return app.feishu_source === 'invalid' ? '飞书：配置无效' : '飞书：未配置';
  const labels = {
    app: '专属群',
    package_default: '应用默认群',
    platform_default: '平台默认群',
  };
  return `飞书：${app.feishu_target_label || labels[app.feishu_source] || '已配置'}`;
}

function renderTaskAppList() {
  const list = document.getElementById('task-app-list');
  if (!list) return;
  if (!taskApps.length) {
    list.innerHTML = '<div class="job-empty">暂无应用分组</div>';
    return;
  }
  list.innerHTML = taskApps.map(app => {
    const businessLines = (Array.isArray(app.business_lines) && app.business_lines.length ? app.business_lines : defaultBusinessLines());
    const businessText = businessLines.map(item => `${item.name}${item.enabled === false ? '（已停用）' : ''}`).join('、');
    return `
    <div class="app-row">
      <div class="app-row-main" onclick="editTaskApp('${escapeHtml(app.package)}')">
        <div class="app-row-name">${escapeHtml(app.name || app.package)}${app.enabled === false ? ' · 已停用' : ''}</div>
        <div class="app-row-sub">${escapeHtml(app.package)} · 业务线：${escapeHtml(businessText)} · 项目：${escapeHtml(app.sonic_project_name || app.sonic_project_id || '未绑定')} · 测试套：${escapeHtml(app.sonic_suite_name || app.sonic_suite_id || '未绑定')} · ${escapeHtml(taskAppFeishuLabel(app))} · ${(app.modules || []).length} 个模块：${escapeHtml((app.modules || []).join('、'))}</div>
      </div>
      <button class="btn-sm" onclick="editTaskApp('${escapeHtml(app.package)}')">编辑</button>
      <button class="btn-sm danger" onclick="deleteTaskApp('${escapeHtml(app.package)}')">删除</button>
    </div>
  `;
  }).join('');
}

async function saveTaskApp() {
  if (!validateTaskAppBasicInfo()) return;
  const name = document.getElementById('task-app-name').value.trim();
  const packageName = document.getElementById('task-app-package').value.trim();
  const iosBundle = document.getElementById('task-app-ios-bundle').value.trim();
  const sonicProjectName = document.getElementById('task-app-sonic-project-name').value.trim();
  const sonicProjectId = document.getElementById('task-app-sonic-project-id').value.trim();
  const sonicSuiteName = document.getElementById('task-app-sonic-suite-name').value.trim();
  const sonicSuiteId = document.getElementById('task-app-sonic-suite-id').value.trim();
  const feishuWebhook = document.getElementById('task-app-feishu-webhook').value.trim();
  let businessLines;
  try {
    businessLines = readTaskAppBusinessLines();
  } catch (error) {
    showToast(error.message || '请检查业务线配置', 'error');
    return;
  }
  const retainedTemporaryModules = (taskApps.find(app => app.package === packageName)?.modules || []).filter(isTemporaryAgentModule);
  const selectedModules = [...new Set([
    ...Array.from(document.querySelectorAll('.task-app-module-check:checked')).map(input => input.value),
    ...retainedTemporaryModules
  ])];
  try {
    const data = await apiRequest('/task-app', {
      method: 'POST',
      body: JSON.stringify({
        name,
        package: packageName,
        platform_mappings: {android: packageName, ...(iosBundle ? {ios: iosBundle} : {})},
        enabled: document.getElementById('task-app-enabled').checked,
        business_lines: businessLines,
        modules: selectedModules,
        sonic_project_name: sonicProjectName,
        sonic_project_id: sonicProjectId,
        sonic_suite_name: sonicSuiteName,
        sonic_suite_id: sonicSuiteId,
        feishu_webhook: feishuWebhook
      })
    });
    taskApps = taskApps.filter(app => app.package !== data.app.package);
    taskApps.push(data.app);
    taskApps.sort((a, b) => (a.name || a.package).localeCompare(b.name || b.package, 'zh-Hans-CN'));
    taskAppModuleAssignmentMode = false;
    taskAppModuleAssignmentPackage = '';
    clearTaskAppForm();
    renderTaskAppModal();
    renderModules();
    if (activeWorkflow === 'app_config') showAppConfigCenter();
    if (activeWorkflow === 'feishu_config') showFeishuConfigCenter();
    refreshBusinessLineControls();
    closeModal('modal-task-apps');
    showToast(`应用已保存${data.app.sonic_suite_id ? '，Sonic 测试套已绑定' : ''}`, 'success');
  } catch(e) {
    showToast(e.message || '保存应用分组失败', 'error');
  }
}

async function diagnoseSonic() {
  const target = document.getElementById('sonic-diagnose-result');
  try {
    const data = await apiRequest('/sonic/diagnose', {
      method: 'POST',
      body: JSON.stringify({})
    });
    const matched = (data.apps || []).filter(item => item.matched).length;
    const recommendations = data.recommendations || [];
    const auth = data.auth || {};
    const authSource = auth.active_source === 'static_token_fallback'
      ? '账号密码登录失败，正使用兼容 Token'
      : (auth.preferred_source === 'login' ? '账号密码自动登录' : (auth.preferred_source === 'static_token' ? '兼容 Token' : '未配置'));
    const authState = auth.login_configured
      ? (auth.login_ok === true ? '登录成功' : (auth.login_ok === false ? `登录失败：${auth.login_error || '未知错误'}` : '待验证'))
      : '未配置账号密码';
    const apps = (data.apps || []).map(item => {
      const suite = item.suite || {};
      const suiteState = suite.matched ? `${suite.name || suite.id}（${suite.case_count || 0} 条）` : (suite.configured ? `绑定异常：${suite.error || '未匹配'}` : '未绑定测试套');
      return `${item.name || item.package}：项目${item.matched ? '已匹配' : '未匹配'}，${suiteState}`;
    });
    if (target) {
      target.style.display = 'block';
      target.innerHTML = `<strong>Sonic 接入诊断</strong><br>认证方式：${escapeHtml(authSource)}；${escapeHtml(authState)}<br>项目 ${data.projects.length} 个，应用匹配 ${matched}/${(data.apps || []).length}<br>${apps.map(escapeHtml).join('<br>')}<br><br><strong>下一步</strong><br>${recommendations.map(escapeHtml).join('<br>')}`;
    }
    showToast(`Sonic 诊断完成：应用匹配 ${matched}/${(data.apps || []).length}`, 'success');
    console.log('Sonic diagnose', data);
  } catch(e) {
    if (target) {
      target.style.display = 'block';
      target.textContent = e.message || 'Sonic 诊断失败，请检查服务端配置';
    }
    showToast(e.message || 'Sonic 诊断失败，请检查 Sonic 地址和自动登录配置', 'error');
  }
}

function sonicStateText(state) {
  const map = {
    bridge: '已同步',
    legacy: '旧模板待迁移',
    mixed: '旧/重复步骤待清理',
    not_published: '未同步',
    missing: '缺少脚本步骤',
    project_missing: '未绑定项目'
  };
  return map[state] || state || '未知';
}

function renderSonicStatusRows(rows, containerId) {
  const list = document.getElementById(containerId);
  if (!list) return;
  if (!rows || !rows.length) {
    list.innerHTML = '<div class="job-empty">暂无需要维护的 Sonic 数据。日常同步请到「用例资产」操作。</div>';
    return;
  }
  const actionLabels = {
    migrate: '可自动清理',
    manual: '需人工处理',
    skip: '无需处理',
    bridge: '已托管',
    legacy: '旧模板',
    mixed: '重复步骤',
    project_missing: '项目未绑定'
  };
  list.innerHTML = rows.map(row => {
    const action = row.action || row.step_state || '';
    const matched = row.matched_case || {};
    const title = row.sonic_case_name || row.task_name || matched.task_name || '未命名用例';
    const state = row.step_label || sonicStateText(row.step_state);
    const mod = matched.module || row.module || '';
    const file = matched.file || row.file || '';
    const taskName = row.task_name || row.taskName || matched.task_name || row.sonic_case_name || '';
    const hasTaskMatch = Boolean(mod && file && taskName);
    const caseInfo = hasTaskMatch
      ? `${mod}/${file} · ${taskName}`
      : '未匹配';
    const canTaskRun = hasTaskMatch && !['manual', 'legacy', 'mixed', 'project_missing'].includes(action);
    const runActions = canTaskRun ? `
      <div class="sonic-status-actions">
        <button class="btn-sm success" onclick="openFileAndRunTask(${jsArg(mod)}, ${jsArg(file)}, ${jsArg(taskName)})">Runner 单条调试</button>
      </div>
    ` : '';
    const matchText = hasTaskMatch
      ? `匹配方式：${escapeHtml(row.match_type || (matched.task_name ? '名称规则' : 'Task 路径'))}`
      : '匹配方式：未找到对应 YAML';
    const reasonText = row.reason || (row.case_id || matched.case_id ? `case_id：${row.case_id || matched.case_id}` : '');
    return `
      <div class="sonic-status-row ${escapeHtml(action)}">
        <div class="sonic-status-title">
          <span>${escapeHtml(title)}</span>
          <b>${escapeHtml(actionLabels[action] || state || '状态未知')}</b>
        </div>
        <div class="sonic-status-meta">
          Sonic：${escapeHtml(row.project_name || row.sonic_project_name || row.project_id || '-')} / case ${escapeHtml(row.sonic_case_id || '-')} / ${escapeHtml(state)}<br>
          Task：${escapeHtml(caseInfo)}<br>
          ${matchText}<br>
          ${reasonText ? `处理建议：${escapeHtml(reasonText)}` : ''}
        </div>
        ${runActions}
      </div>
    `;
  }).join('');
}

function setSonicStatusActionMode(mode='scan') {
  const rescan = document.getElementById('sonic-action-rescan');
  const migrate = document.getElementById('sonic-action-migrate');
  const refresh = document.getElementById('sonic-action-refresh');
  if (rescan) rescan.style.display = mode === 'scan' ? '' : 'none';
  if (migrate) migrate.style.display = mode === 'scan' ? '' : 'none';
  if (refresh) refresh.style.display = mode === 'refresh' ? 'none' : '';
}

function setSonicMigrationAvailability(migratable = 0, manual = 0) {
  lastSonicMigratable = Math.max(0, Number(migratable || 0));
  const migrate = document.getElementById('sonic-action-migrate');
  if (!migrate) return;
  migrate.disabled = lastSonicMigratable === 0;
  migrate.title = lastSonicMigratable
    ? `清理 ${lastSonicMigratable} 条已精确匹配的旧/重复步骤`
    : `当前 0 条可自动清理${Number(manual || 0) ? `，${Number(manual)} 条需人工处理` : ''}`;
}

async function openFileAndRunTask(mod, file, taskName='') {
  const opened = await openFile(mod, file);
  if (!opened) return;
  const ta = document.getElementById('editor');
  const tasks = parseYamlTasks(ta?.value || '');
  const index = tasks.findIndex(task => task.name === taskName);
  if (index >= 0) jumpToTask(index);
  showRunSelectedTask();
}

async function refreshSonicPreview(force=false) {
  const list = document.getElementById('sonic-preview-list');
  const sub = document.getElementById('sonic-preview-sub');
  if (!list || !sub || !currentModule || !currentFile) return;
  if (!canAccessGlobalSonic()) {
    sonicStatusData = null;
    sub.textContent = sonicAccessReason();
    list.innerHTML = '';
    return;
  }
  if (!force && sonicStatusData?.module === currentModule && sonicStatusData?.file === currentFile) {
    renderSonicPreview();
    return;
  }
  sub.textContent = '正在读取同步状态...';
  try {
    const data = await apiRequest(`/sonic/status?module=${encodeURIComponent(currentModule)}&file=${encodeURIComponent(currentFile)}`);
    sonicStatusData = { module: currentModule, file: currentFile, ...data };
    renderSonicPreview();
  } catch(e) {
    sub.textContent = '同步至 Sonic 平台检查读取失败';
    list.innerHTML = `<div class="generate-knowledge-empty">${escapeHtml(e.message || '读取失败')}</div>`;
  }
}

function renderSonicPreview() {
  const list = document.getElementById('sonic-preview-list');
  const sub = document.getElementById('sonic-preview-sub');
  if (!list || !sub) return;
  const rows = sonicStatusData?.cases || [];
  const summary = sonicStatusData?.summary || {};
  const total = summary.total || rows.length || 0;
  sub.textContent = `共 ${total} 条，已同步 ${summary.bridge || 0}，旧模板 ${summary.legacy || 0}，待清理 ${summary.mixed || 0}，未同步 ${summary.missing || 0}${total > 3 ? '，下方可滚动查看全部' : ''}`;
  if (!rows.length) {
    list.innerHTML = '<div class="generate-knowledge-empty">当前 YAML 还没有可同步的用例。</div>';
    return;
  }
  const legacyRisk = (summary.legacy || 0) + (summary.mixed || 0);
  const warning = legacyRisk
    ? `<div class="sonic-risk-alert">发现 ${legacyRisk} 条旧或重复脚本。它们在 Sonic 执行时可能绕过 Task 汇总通知，继续发送旧报告或乱码消息。运行测试套前请先点击“套件体检”清理。</div>`
    : '';
  list.innerHTML = warning + rows.map(row => `
    <div class="sonic-sync-row ${escapeHtml(row.step_state || '')}">
      <div class="sonic-sync-name">${escapeHtml(row.task_name || row.sonic_case_name || '未命名用例')}</div>
      <div class="sonic-sync-meta">
        ${escapeHtml(sonicStateText(row.step_state))}${row.sonic_case_id ? ` · Sonic case ${escapeHtml(row.sonic_case_id)}` : ''}<br>
        ${escapeHtml(row.case_id || '')}
      </div>
    </div>
  `).join('');
  updateToolbarState(summary.mixed ? `Sonic 有 ${summary.mixed} 条旧/重复步骤待清理` : (summary.legacy ? `Sonic 有 ${summary.legacy} 条旧模板待迁移` : ''));
}

async function showCurrentFileSonicStatus() {
  if (!canAccessGlobalSonic()) {
    showToast(sonicAccessReason(), 'error');
    return;
  }
  if (!requireCurrentYaml('查看同步至 Sonic 平台检查')) return;
  setSonicStatusActionMode('status');
  document.getElementById('sonic-status-title').textContent = '当前 YAML 的同步至 Sonic 平台状态';
  document.getElementById('sonic-status-summary').textContent = '正在读取当前文件同步状态...';
  document.getElementById('sonic-status-list').innerHTML = '<div class="job-empty">正在加载...</div>';
  openModal('modal-sonic-status');
  try {
    const data = await apiRequest(`/sonic/status?module=${encodeURIComponent(currentModule)}&file=${encodeURIComponent(currentFile)}`);
    sonicStatusData = { module: currentModule, file: currentFile, ...data };
    const s = data.summary || {};
    const risk = (s.legacy || 0) + (s.mixed || 0);
    const warning = risk ? ` 风险：${risk} 条旧/重复脚本仍可能单独发送旧报告或乱码消息，请清理后再执行 Sonic 测试套。` : '';
    document.getElementById('sonic-status-summary').textContent = `当前文件：${currentModule}/${currentFile}。共 ${s.total || 0} 条，已同步 ${s.bridge || 0}，旧模板 ${s.legacy || 0}，待清理 ${s.mixed || 0}，未同步 ${s.missing || 0}。${warning}`;
    renderSonicStatusRows(data.cases || [], 'sonic-status-list');
    renderSonicPreview();
  } catch(e) {
    document.getElementById('sonic-status-summary').textContent = e.message || '读取同步至 Sonic 平台检查失败';
    document.getElementById('sonic-status-list').innerHTML = '';
  }
}

async function scanLegacySonicCases(scope='auto') {
  const payload = scope === 'all' ? {} : (currentFile ? { module: currentModule, file: currentFile } : {});
  lastSonicScanPayload = payload;
  setSonicStatusActionMode('scan');
  document.getElementById('sonic-status-title').textContent = payload.file ? '当前 YAML 的 Sonic 维护检查' : 'Sonic 旧步骤维护检查';
  document.getElementById('sonic-status-summary').textContent = '正在扫描 Sonic 中的历史旧模板、重复 Midscene 步骤，并尝试匹配 Task YAML 用例...';
  document.getElementById('sonic-status-list').innerHTML = '<div class="job-empty">正在扫描...</div>';
  setSonicMigrationAvailability(0, 0);
  openModal('modal-sonic-status');
  try {
    const data = await apiRequest('/sonic/scan-legacy', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    const risk = (data.legacy || 0) + (data.mixed || 0);
    const warning = risk ? ' 未清理前可能绕开汇总通知，单独发送旧报告或乱码消息。' : ' 当前未发现旧 Midscene 步骤。';
    document.getElementById('sonic-status-summary').textContent = `维护扫描完成：旧模板 ${data.legacy || 0} 条，重复残留 ${data.mixed || 0} 条，可自动清理 ${data.migratable || 0} 条，需要人工处理 ${data.manual || 0} 条。${warning} 新 YAML 同步请在「用例资产」里操作。`;
    setSonicMigrationAvailability(data.migratable || 0, data.manual || 0);
    renderSonicStatusRows(data.rows || [], 'sonic-status-list');
  } catch(e) {
    document.getElementById('sonic-status-summary').textContent = e.message || '扫描失败';
    document.getElementById('sonic-status-list').innerHTML = '';
  }
}

async function rescanLegacySonicCases() {
  const scope = lastSonicScanPayload && Object.keys(lastSonicScanPayload).length === 0 ? 'all' : 'auto';
  return scanLegacySonicCases(scope);
}

async function migrateLegacySonicCases() {
  const payload = lastSonicScanPayload || (currentFile ? { module: currentModule, file: currentFile } : {});
  if (!lastSonicMigratable) {
    showToast('当前 0 条可自动清理，请按列表建议人工处理', 'warn');
    return;
  }
  if (!confirm('确认清理可自动匹配的 Sonic 旧/重复 Midscene 步骤？\n\n系统会按 Task YAML 的 case_id 补齐桥接脚本，并删除残留旧步骤；不会修改 YAML、不触发执行。')) return;
  document.getElementById('sonic-status-summary').textContent = '正在按 Task YAML 匹配结果清理旧/重复步骤...';
  try {
    const data = await apiRequest('/sonic/migrate-legacy', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    document.getElementById('sonic-status-summary').textContent = `处理完成：已清理 ${data.migrated || 0}/${data.migratable || 0} 条，需要人工处理 ${data.manual || 0} 条，正在复检是否仍有旧步骤...`;
    await refreshSonicPreview(true);
    const migrated = Number(data.migrated || 0);
    const manual = Number(data.manual || 0);
    showToast(migrated ? `✓ Sonic 旧/重复步骤已清理：${migrated} 条` : `没有可自动清理项，仍需人工处理 ${manual} 条`, migrated ? 'success' : 'warn');
    await rescanLegacySonicCases();
  } catch(e) {
    showToast(e.message || '迁移失败', 'error');
    document.getElementById('sonic-status-summary').textContent = e.message || '迁移失败';
  }
}

async function refreshSonicBridgeScripts(scope='auto') {
  const payload = scope === 'all' ? {} : (lastSonicScanPayload || (currentFile ? { module: currentModule, file: currentFile } : {}));
  const isAll = Object.keys(payload || {}).length === 0;
  const scopeText = isAll ? '全部已托管 Sonic 用例' : `当前范围 ${payload.module || ''}${payload.file ? `/${payload.file}` : ''}`;
  if (!confirm(`确认刷新 ${scopeText} 的桥接脚本？\n\n这个动作只更新 Sonic 中保存的 Groovy 引导脚本和当前 runner token，不修改 YAML、不改基线、不触发执行。`)) return;
  setSonicStatusActionMode('refresh');
  document.getElementById('sonic-status-title').textContent = isAll ? '刷新全部 Sonic 桥接脚本' : '刷新当前范围桥接脚本';
  document.getElementById('sonic-status-summary').textContent = '正在刷新 Sonic 中已托管用例的桥接脚本...';
  document.getElementById('sonic-status-list').innerHTML = '<div class="job-empty">正在刷新...</div>';
  openModal('modal-sonic-status');
  try {
    const data = await apiRequest('/sonic/refresh-bridges', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    const failed = Number(data.failed || 0);
    const skipped = Number(data.skipped || 0);
    document.getElementById('sonic-status-summary').textContent =
      `刷新完成：已刷新 ${data.refreshed || 0}/${data.matched || 0} 条，失败 ${failed} 条，未匹配跳过 ${skipped} 条。这个动作只更新 Sonic Groovy 桥接脚本，不修改 YAML。`;
    renderSonicStatusRows((data.results || []).map(item => ({
      ...item,
      action: item.status === 'failed' ? 'manual' : (item.refreshed ? 'migrate' : 'skip'),
      reason: item.error || item.reason || (item.refreshed ? '已刷新为当前桥接脚本和 runner token' : '已跳过'),
      step_label: item.status === 'failed' ? '刷新失败' : (item.refreshed ? '已刷新' : item.step_label)
    })), 'sonic-status-list');
    showToast(failed ? `桥接脚本刷新完成，但 ${failed} 条失败` : `✓ 桥接脚本刷新完成：${data.refreshed || 0} 条`, failed ? 'error' : 'success');
    await refreshSonicPreview(true);
  } catch(e) {
    showToast(e.message || '刷新桥接脚本失败', 'error');
    document.getElementById('sonic-status-summary').textContent = e.message || '刷新桥接脚本失败';
  }
}

function renderPublishCheckResult(data) {
  setSonicStatusActionMode('status');
  const rows = [];
  (data.blockers || []).forEach(text => rows.push({ action: 'manual', sonic_case_name: '阻断项', reason: text, step_label: '不可同步' }));
  (data.warnings || []).forEach(text => rows.push({ action: 'migrate', sonic_case_name: '提醒', reason: text, step_label: '同步前提醒' }));
  (data.fixes || []).forEach(text => rows.push({ action: 'skip', sonic_case_name: '自动处理', reason: text, step_label: '同步时处理' }));
  (data.sonic || []).forEach(row => rows.push({ ...row, action: ['legacy', 'mixed'].includes(row.step_state) ? 'migrate' : 'skip', reason: row.step_label }));
  document.getElementById('sonic-status-title').textContent = '同步前检查';
  document.getElementById('sonic-status-summary').textContent = data.canPublish
    ? `检查通过：${data.app_name || data.app_package || ''}，${(data.cases || []).length} 条用例可同步。`
    : `检查未通过：${(data.blockers || []).length} 个阻断项需要先处理。`;
  renderSonicStatusRows(rows, 'sonic-status-list');
  openModal('modal-sonic-status');
}

function renderSonicPublishResult(data, title='同步至 Sonic 平台结果') {
  const results = data.results || [];
  const rows = [];
  results.forEach(item => {
    const caseRows = (item.result || {}).results || [];
    if (caseRows.length) {
      caseRows.forEach(caseRow => rows.push({
        action: caseRow.status === 'failed' ? 'manual' : 'bridge',
        sonic_case_name: caseRow.task_name || caseRow.sonic_case_name || item.file,
        module: caseRow.module || item.module,
        file: caseRow.file || item.file,
        task_name: caseRow.task_name || '',
        case_id: caseRow.case_id || '',
        sonic_case_id: caseRow.sonic_case_id || '',
        project_name: caseRow.project_name || caseRow.sonic_project_name || '',
        step_label: caseRow.status === 'failed' ? '同步失败' : '已同步',
        reason: caseRow.error || caseRow.message || item.message || '',
      }));
    } else {
      rows.push({
        action: item.status === 'failed' || !item.ok ? 'manual' : 'bridge',
        sonic_case_name: item.file || '同步结果',
        module: item.module || '',
        file: item.file || '',
        step_label: item.status === 'failed' || !item.ok ? '同步失败' : '已同步',
        reason: item.error || item.message || '',
      });
    }
  });
  const totalFiles = data.total_files ?? data.total ?? results.length;
  const totalCases = data.total_cases ?? results.reduce((sum, item) => sum + (item.case_count || ((item.result || {}).results || []).length || 0), 0);
  const syncedCases = data.synced_cases ?? rows.filter(row => row.action !== 'manual').length;
  const failedFiles = data.failed || results.filter(item => item.status === 'failed' || !item.ok).length;
  document.getElementById('sonic-status-title').textContent = title;
  document.getElementById('sonic-status-summary').textContent =
    failedFiles
      ? `同步完成但有失败：文件 ${totalFiles} 个，用例 ${totalCases} 条，成功 ${syncedCases} 条，失败文件 ${failedFiles} 个。请查看下方每条结果。`
      : `同步成功：文件 ${totalFiles} 个，用例 ${totalCases} 条，成功 ${syncedCases} 条。下方可查看 Sonic case 和 Task case_id。`;
  renderSonicStatusRows(rows, 'sonic-status-list');
  openModal('modal-sonic-status');
}

function selectedSonicFiles() {
  return [...selectedFiles].map(key => {
    const parts = String(key || '').split('::');
    const mod = parts.shift() || '';
    const file = parts.join('::');
    return { module: mod, file };
  }).filter(item => item.module && item.file && modules[item.module]?.includes(item.file) && /\.ya?ml$/i.test(item.file));
}

function selectedAssetRowsForCurrentFilters(rows=assetRowsForCurrentFilters()) {
  return (rows || []).filter(row => selectedFiles.has(fileKey(row.mod, row.file)));
}

function selectedSonicFilesForCurrentFilters() {
  return selectedAssetRowsForCurrentFilters().map(row => ({ module: row.mod, file: row.file }));
}

function sonicBatchItemNeedsForce(item) {
  const status = fileMeta(item.module, item.file).status || 'draft';
  return !['active', 'baseline'].includes(status);
}

async function publishSonicBatchItems(items, options={}) {
  const targetItems = (items || [])
    .filter(item => item && item.module && item.file && /\.ya?ml$/i.test(item.file))
    .map(item => ({ module: item.module, file: item.file }));
  if (!targetItems.length) {
    showToast('请先选择要同步的 YAML 文件', 'error');
    return;
  }
  const uniqueMap = new Map();
  targetItems.forEach(item => uniqueMap.set(fileKey(item.module, item.file), item));
  const uniqueItems = [...uniqueMap.values()];
  const forceCount = uniqueItems.filter(sonicBatchItemNeedsForce).length;
  const scopeText = options.scopeText || `${uniqueItems.length} 个 YAML`;
  const warning = forceCount ? `\n\n注意：其中 ${forceCount} 个文件还不是“已入库/基线”，会按强制同步处理。` : '';
  if (!confirm(`确认同步 ${scopeText} 至 Sonic 平台？${warning}\n\n同步后 Sonic 用例会通过 case_id 回 Task 平台拉取最新版 YAML。`)) return;
  try {
    showToast('正在同步至 Sonic 平台，请稍候...', 'success');
    const data = await apiRequest('/sonic/publish-batch', {
      method: 'POST',
      body: JSON.stringify({
        items: uniqueItems.map(item => ({
          ...item,
          force: sonicBatchItemNeedsForce(item),
        })),
      })
    });
    const failed = Number(data.failed || 0);
    const summary = `文件 ${data.total_files || 0} 个，用例 ${data.total_cases || 0} 条`;
    showToast(failed ? `同步至 Sonic 平台完成：${summary}，失败 ${failed} 个文件` : `✓ 已同步至 Sonic 平台：${summary}`, failed ? 'error' : 'success');
    await refreshSonicPreview(true);
    await loadModules({force: true});
    renderSonicPublishResult(data, options.title || '批量同步结果');
  } catch(e) {
    showToast(e.message || '同步至 Sonic 平台失败', 'error');
  }
}

async function publishSelectedFilesToSonic() {
  const items = selectedSonicFilesForCurrentFilters();
  const hiddenSelectedCount = Math.max(0, selectedSonicFiles().length - items.length);
  await publishSonicBatchItems(items, {
    scopeText: `当前列表已选 ${items.length} 个 YAML${hiddenSelectedCount ? `（另有 ${hiddenSelectedCount} 个非当前列表选择不会同步）` : ''}`,
    title: '已选 YAML 同步结果',
  });
}

async function runSonicPublishCheck(taskName) {
  const data = await apiRequest('/sonic/publish-check', {
    method: 'POST',
    body: JSON.stringify({ module: currentModule, file: currentFile, taskName: taskName || '' })
  });
  if (!data.canPublish) {
    renderPublishCheckResult(data);
    throw new Error('同步前检查未通过');
  }
  if ((data.warnings || []).length || (data.fixes || []).length) {
    renderPublishCheckResult(data);
    if (!confirm(`同步前检查通过，但有 ${(data.warnings || []).length + (data.fixes || []).length} 条提醒。确认继续同步吗？`)) {
      throw new Error('已取消同步');
    }
  }
  return data;
}

async function deleteTaskApp(packageName) {
  if (!confirm(`确认删除应用分组「${packageName}」？不会删除 YAML 文件。`)) return;
  try {
    await apiRequest(`/task-app?package=${encodeURIComponent(packageName)}`, { method: 'DELETE' });
    taskApps = taskApps.filter(app => app.package !== packageName);
    if (document.getElementById('task-app-package').value.trim() === packageName) {
      clearTaskAppForm();
      if (typeof FormSteps !== 'undefined') FormSteps.goTo(0);
    }
    const selectedModules = new Set(Array.from(document.querySelectorAll('.task-app-module-check:checked')).map(input => input.value));
    renderTaskAppModal();
    document.querySelectorAll('.task-app-module-check').forEach(input => input.checked = selectedModules.has(input.value));
    renderModules();
    if (activeWorkflow === 'app_config') showAppConfigCenter();
    if (activeWorkflow === 'feishu_config') showFeishuConfigCenter();
    showToast('✓ 应用分组已删除', 'success');
  } catch(e) {
    showToast(e.message || '删除应用分组失败', 'error');
  }
}

async function publishCurrentFileToSonic() {
  if (!requireCurrentYaml('同步至 Sonic 平台')) return;
  const meta = fileMeta(currentModule, currentFile);
  const status = meta.status || 'draft';
  const force = status !== 'active' && status !== 'baseline';
  if (force && !confirm('当前文件还不是“已入库/基线”状态。为了避免把草稿同步至 Sonic 平台，建议先标记状态。确认仍要强制同步吗？')) {
    return;
  }
  const taskName = detectSelectedTaskName() || '';
  const scopeText = taskName ? `当前选中用例「${taskName}」` : '当前 YAML 文件中的全部用例';
  if (!confirm(`确认同步 ${scopeText} 至 Sonic 平台？\n\n同步后 Sonic 用例会通过 case_id 回 Task 平台拉取最新版 YAML。`)) return;
  const btn = document.getElementById('btn-publish-sonic');
  const oldText = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '同步中...';
  }
  try {
    const saved = await saveFile({showSuccess:false});
    if (!saved) throw new Error('当前文件为空，无法同步');
    await runSonicPublishCheck(taskName);
    const data = await apiRequest('/sonic/publish', {
      method: 'POST',
      body: JSON.stringify({
        module: currentModule,
        file: currentFile,
        taskName,
        force
      })
    });
    const count = (data.results || []).length;
    const failed = (data.results || []).filter(item => item.status === 'failed').length;
    const pinned = (data.caseIdChanges || []).length;
    showToast(failed ? `同步至 Sonic 平台完成，但 ${failed}/${count} 个失败` : `✓ 已同步至 Sonic 平台：${count} 条${pinned ? `，已固化 ${pinned} 个 case_id` : ''}`, failed ? 'error' : 'success');
    renderSonicPublishResult({
      ...data,
      total_files: 1,
      total_cases: count,
      synced_cases: Math.max(0, count - failed),
      failed: failed ? 1 : 0,
      results: [{
        module: currentModule,
        file: currentFile,
        status: failed ? 'failed' : 'success',
        ok: !failed,
        message: failed ? `失败 ${failed}/${count} 条` : `同步 ${count}/${count} 条用例`,
        result: data,
      }],
    }, taskName ? '单条用例同步结果' : '当前 YAML 同步结果');
    if (pinned) {
      showEditor(await apiTextRequest(`/file?module=${encodeURIComponent(currentModule)}&file=${encodeURIComponent(currentFile)}`));
    }
    await refreshSonicPreview(true);
    await loadModules({force: true});
  } catch(e) {
    showToast(e.message || '同步至 Sonic 平台失败', 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = oldText || '同步至 Sonic 平台';
    }
  }
}

async function publishCurrentModuleToSonic() {
  if (!currentModule || !modules[currentModule]) {
    showToast('请先选择一个模块', 'error');
    return;
  }
  const files = [...(modules[currentModule] || [])].filter(file => file.endsWith('.yaml') || file.endsWith('.yml'));
  if (!files.length) {
    showToast('当前模块没有 YAML 文件', 'error');
    return;
  }
  const selectedInModule = [...selectedFiles]
    .map(key => key.split('::'))
    .filter(([mod, file]) => mod === currentModule && files.includes(file))
    .map(([, file]) => file);
  const targetFiles = selectedInModule.length ? selectedInModule : files;
  await publishSonicBatchItems(targetFiles.map(file => ({ module: currentModule, file })), {
    scopeText: selectedInModule.length
      ? `模块「${currentModule}」中已选 ${selectedInModule.length} 个 YAML`
      : `模块「${currentModule}」全部 ${targetFiles.length} 个 YAML`,
    title: selectedInModule.length ? '已选 YAML 同步结果' : '模块同步结果',
  });
}
