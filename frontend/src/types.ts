export interface Skill {
  tool_name: string
  description: string
  capability_lease: 'pure_compute' | 'network_read'
  approved: boolean
  usage_count: number
  source_code: string
  live: boolean
}

export type StageNode = 'lookup' | 'synthesize' | 'security_gate' | 'sandbox' | 'register' | 'fail'

export interface StageEvent {
  type: 'stage'
  node: StageNode
  execution_mode: 'pending' | 'warm_start' | 'cold_start'
  attempt: number
  error_feedback: string | null
}

export interface DoneEvent {
  type: 'done'
  status: 'running' | 'succeeded' | 'failed'
  execution_mode: string
  tool_name: string | null
  attempt: number
  loaded: boolean
  error_feedback: string | null
}

export type ForgeEvent = StageEvent | DoneEvent
