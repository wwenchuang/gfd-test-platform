import type { LocationQuery } from 'vue-router'
import type { ExecutionCaseResult } from '../api/contracts'

// Undefined means ordinary browsing. An invalid explicit selector must not become ordinary browsing.
export function requestedCaseId(query: LocationQuery): string | undefined {
  if (!('executionCaseId' in query)) return undefined
  const id = query.executionCaseId
  return typeof id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(id) ? id : ''
}

export function exactCase(rows: ExecutionCaseResult[], id?: string): ExecutionCaseResult | null {
  if (id === undefined) return rows[0] || null
  if (!id) return null
  const selected = rows.filter(item => item.execution_case_id === id)
  return selected.length === 1 ? selected[0] : null
}
