import { useState } from 'react'
import { streamForge } from '../api'
import type { DoneEvent, StageNode } from '../types'

const STAGE_ORDER: StageNode[] = ['lookup', 'synthesize', 'security_gate', 'sandbox', 'register']

const STAGE_LABELS: Record<StageNode, string> = {
  lookup: 'Lookup',
  synthesize: 'Synthesize',
  security_gate: 'AST Gate',
  sandbox: 'Docker Sandbox',
  register: 'Register & Hot-Load',
  fail: 'Failed',
}

const MAX_ATTEMPTS = 3

interface ForgeRunnerProps {
  onForgeComplete: () => void
}

export function ForgeRunner({ onForgeComplete }: ForgeRunnerProps) {
  const [taskDescription, setTaskDescription] = useState('')
  const [isRunning, setIsRunning] = useState(false)
  const [reachedStages, setReachedStages] = useState<Set<StageNode>>(new Set())
  const [currentNode, setCurrentNode] = useState<StageNode | null>(null)
  const [executionMode, setExecutionMode] = useState<string>('pending')
  const [attempt, setAttempt] = useState(1)
  const [errorFeedback, setErrorFeedback] = useState<string | null>(null)
  const [doneEvent, setDoneEvent] = useState<DoneEvent | null>(null)
  const [runError, setRunError] = useState<string | null>(null)

  const handleForge = async () => {
    if (!taskDescription.trim() || isRunning) return

    setIsRunning(true)
    setReachedStages(new Set())
    setCurrentNode(null)
    setExecutionMode('pending')
    setAttempt(1)
    setErrorFeedback(null)
    setDoneEvent(null)
    setRunError(null)

    try {
      await streamForge(taskDescription, (event) => {
        if (event.type === 'stage') {
          setCurrentNode(event.node)
          setReachedStages((prev) => new Set(prev).add(event.node))
          setExecutionMode(event.execution_mode)
          setAttempt(event.attempt)
          setErrorFeedback(event.error_feedback)
        } else {
          setDoneEvent(event)
          setExecutionMode(event.execution_mode)
          setAttempt(event.attempt)
          setErrorFeedback(event.error_feedback)
        }
      })
      onForgeComplete()
    } catch (err) {
      setRunError(err instanceof Error ? err.message : 'Forge run failed')
    } finally {
      setIsRunning(false)
    }
  }

  const isWarmStart = executionMode === 'warm_start'

  return (
    <section className="panel">
      <h2>Forge Runner &amp; Live Pipeline Tracker</h2>

      <div className="forge-input-row">
        <input
          type="text"
          placeholder="Describe the tool you need, e.g. 'parse an ISO-8601 duration string'"
          value={taskDescription}
          onChange={(e) => setTaskDescription(e.target.value)}
          disabled={isRunning}
          onKeyDown={(e) => {
            if (e.key === 'Enter') handleForge()
          }}
        />
        <button type="button" onClick={handleForge} disabled={isRunning || !taskDescription.trim()}>
          {isRunning ? 'Forging…' : 'Forge Tool'}
        </button>
      </div>

      <div className="stage-tracker">
        {STAGE_ORDER.map((stage) => {
          const reached = reachedStages.has(stage)
          const active = currentNode === stage && isRunning
          return (
            <div
              key={stage}
              className={`stage-pill ${reached ? 'reached' : ''} ${active ? 'active' : ''}`}
            >
              {STAGE_LABELS[stage]}
            </div>
          )
        })}
      </div>

      <div className="forge-meta-row">
        {executionMode !== 'pending' && (
          <span className={`badge ${isWarmStart ? 'badge-info' : 'badge-neutral'}`}>
            {isWarmStart ? 'Warm-Start' : 'Cold-Start'}
          </span>
        )}
        {executionMode === 'cold_start' && (
          <span className="badge badge-neutral">
            Attempt {attempt}/{MAX_ATTEMPTS}
          </span>
        )}
        {doneEvent && (
          <span className={`badge ${doneEvent.status === 'succeeded' ? 'badge-success' : 'badge-danger'}`}>
            {doneEvent.status === 'succeeded' ? 'Succeeded' : 'Failed'}
          </span>
        )}
      </div>

      {errorFeedback && (
        <pre className="error-box">{errorFeedback}</pre>
      )}

      {runError && <p className="run-error">{runError}</p>}
    </section>
  )
}
