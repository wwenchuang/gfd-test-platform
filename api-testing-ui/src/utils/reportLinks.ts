import { requestedCaseId } from './executionCaseSelection'
import type { LocationQuery } from 'vue-router'

const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i
// Must match the root workbench trace grammar. Never use a caller-supplied return URL.
const trace = /^(r:[\w-]{1,128}:\d{1,20}:\d{1,20}|u:uib_[a-f0-9]{32}|[da]:[\w-]{1,128}(:[\w-]{1,32})?)$/

export function reportLinks(query: LocationQuery) {
  const id = query.execution_id ?? query.executionId
  if (typeof id !== 'string' || !uuid.test(id) || ('execution_id' in query && 'executionId' in query)) return null
  const project = query.project_id ?? query.projectId
  const scoped: Record<string, string> = { executionId: id }
  const caseId = requestedCaseId(query)
  if (caseId !== undefined) scoped.executionCaseId = caseId
  if (typeof project === 'string' && uuid.test(project)) scoped.projectId = project
  const { from_trace, trace_area, trace_run } = query
  if (typeof from_trace !== 'string' || !trace.test(from_trace) || trace_run !== id ||
      (trace_area !== 'issues' && trace_area !== 'history')) return { query: scoped, back: null }

  const params = new URLSearchParams({ workbench_view: trace_area, trace: from_trace, trace_run })
  return {
    query: { ...scoped, from_trace, trace_area, trace_run },
    back: {
      href: '/task-manager.html?' + params,
      label: trace_area === 'issues' ? '返回失败跟进' : '返回执行记录',
    },
  }
}
