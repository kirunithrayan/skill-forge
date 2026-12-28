export interface Skill {
  skill_id: string // a new one for every version of a tool
  tool_name: string
  description: string
  capability_lease: 'pure_compute' | 'network_read'
  approved: boolean
  usage_count: number
  source_code: string
  live: boolean
}

export type Stage = 'lookup' | 'synthesize' | 'security_gate' | 'sandbox' | 'register'

export type ExecutionMode = 'pending' | 'warm_start' | 'cold_start'

/** Sent when a stage begins. */
export interface StageStartedEvent {
  type: 'stage_started'
  node: Stage
  attempt: number
  max_attempts: number
}

/** Sent when a stage has ended; `error_feedback` says why it failed, or is null. */
export interface StageEvent {
  type: 'stage'
  node: Stage | 'fail'
  execution_mode: ExecutionMode
  attempt: number
  max_attempts: number
  error_feedback: string | null
}

/** Always the last event of a run. */
export interface DoneEvent {
  type: 'done'
  status: 'succeeded' | 'failed'
  execution_mode: ExecutionMode
  tool_name: string | null
  match_score: number | null
  attempt: number
  max_attempts: number
  loaded: boolean
  error_feedback: string | null
}

export type ForgeEvent = StageStartedEvent | StageEvent | DoneEvent
