import type { DoneEvent, ExecutionMode, ForgeEvent, Stage } from './types.ts'

export const STAGES: Stage[] = ['lookup', 'synthesize', 'security_gate', 'sandbox', 'register']

export const STAGE_LABELS: Record<Stage, string> = {
  lookup: 'Lookup',
  synthesize: 'Synthesize',
  security_gate: 'AST Gate',
  sandbox: 'Docker Sandbox',
  register: 'Register & Hot-Load',
}

export type StageStatus = 'pending' | 'running' | 'passed' | 'failed' | 'skipped'

export interface FailedStage {
  attempt: number
  stage: Stage
  message: string
}

/** Everything the dashboard shows about one forge run. */
export interface Run {
  stages: Record<Stage, StageStatus>
  mode: ExecutionMode
  attempt: number
  maxAttempts: number
  failures: FailedStage[] // stays visible after the retry, so self-healing can be followed
  result: DoneEvent | null
}

const ALL_PENDING: Run['stages'] = {
  lookup: 'pending',
  synthesize: 'pending',
  security_gate: 'pending',
  sandbox: 'pending',
  register: 'pending',
}

export const NEW_RUN: Run = {
  stages: ALL_PENDING,
  mode: 'pending',
  attempt: 1,
  maxAttempts: 3,
  failures: [],
  result: null,
}

export function applyEvent(run: Run, event: ForgeEvent): Run {
  switch (event.type) {
    case 'stage_started': {
      // Every attempt starts again at synthesize; only the lookup is not repeated.
      const stages =
        event.node === 'synthesize' ? { ...ALL_PENDING, lookup: run.stages.lookup } : run.stages
      return {
        ...run,
        stages: { ...stages, [event.node]: 'running' },
        attempt: event.attempt,
        maxAttempts: event.max_attempts,
      }
    }

    case 'stage': {
      if (event.node === 'fail') return run // only says that no attempt is left
      const failed = event.error_feedback !== null
      return {
        ...run,
        stages: { ...run.stages, [event.node]: failed ? 'failed' : 'passed' },
        mode: event.execution_mode,
        failures:
          event.error_feedback === null
            ? run.failures
            : [
                ...run.failures,
                { attempt: event.attempt, stage: event.node, message: event.error_feedback },
              ],
      }
    }

    case 'done': {
      const stages = { ...run.stages }
      for (const stage of STAGES) {
        if (stages[stage] === 'running') stages[stage] = 'failed' // it ended without a report
        if (stages[stage] === 'pending' && event.execution_mode === 'warm_start') {
          stages[stage] = 'skipped'
        }
      }
      return { ...run, stages, mode: event.execution_mode, result: event }
    }
  }
}

/** What went wrong at the end of the run, unless a failed stage already says so. */
export function finalError(run: Run): string | null {
  const message = run.result?.error_feedback ?? null
  return run.failures.some((failure) => failure.message === message) ? null : message
}

export function describeResult(result: DoneEvent): string {
  if (result.status === 'succeeded') {
    if (result.execution_mode === 'warm_start') {
      const match = Math.round((result.match_score ?? 0) * 100)
      return `Reused ${result.tool_name} from memory (${match}% match). No LLM call was needed.`
    }
    return `Built ${result.tool_name} on attempt ${result.attempt} of ${result.max_attempts}. It is live now.`
  }
  if (result.execution_mode === 'warm_start') return 'The saved tool could not be loaded.'
  return result.attempt >= result.max_attempts
    ? `No tool was built: all ${result.max_attempts} attempts failed.`
    : `No tool was built: the run stopped at attempt ${result.attempt} of ${result.max_attempts}.`
}
