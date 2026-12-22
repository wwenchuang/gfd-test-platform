import type { LoadRun } from '../api/contracts'

export function canStopRun(run: LoadRun): boolean {
  return run.state === 'starting' || run.state === 'running'
}

export function hasLiveLoad(run: LoadRun): boolean {
  return canStopRun(run) || run.state === 'stopping'
}

// The server also sets finished_at on a failed preflight. That alone is not a load result.
export function preferredReport(runs: LoadRun[]): string {
  const completed = runs.find(run => run.state === 'finished'
    || (Boolean(run.started_at) && ['failed', 'cancelled'].includes(run.state)))
  return (completed || runs.find(hasLiveLoad) || runs[0])?.id || ''
}
