import { useState } from 'react'
import { BACKEND_DOWN, streamForge } from '../api'
import { applyEvent, describeResult, finalError, NEW_RUN, STAGE_LABELS, STAGES } from '../pipeline'

interface ForgeRunnerProps {
  onForgeComplete: () => void
  isDisconnected: boolean
}

export function ForgeRunner({ onForgeComplete, isDisconnected }: ForgeRunnerProps) {
  const [taskDescription, setTaskDescription] = useState('')
  const [lastTask, setLastTask] = useState('')
  const [isRunning, setIsRunning] = useState(false)
  const [run, setRun] = useState(NEW_RUN)
  const [connectionError, setConnectionError] = useState<string | null>(null)

  const forge = async (task: string, forceNew: boolean) => {
    if (!task || isRunning) return

    setLastTask(task)
    setRun(NEW_RUN)
    setConnectionError(null)
    setIsRunning(true)
    try {
      await streamForge(task, forceNew, (event) => setRun((current) => applyEvent(current, event)))
    } catch (error) {
      setConnectionError(error instanceof Error ? error.message : String(error))
    } finally {
      setIsRunning(false)
      onForgeComplete()
    }
  }

  const { result } = run
  // The backend is back, so the page must not go on saying that it cannot be reached.
  const isOutdated = connectionError === BACKEND_DOWN && !isDisconnected
  const error = (isOutdated ? null : connectionError) ?? finalError(run)

  return (
    <section className="panel">
      <h2>Forge Runner &amp; Live Pipeline Tracker</h2>

      <form
        className="forge-input-row"
        onSubmit={(event) => {
          event.preventDefault()
          forge(taskDescription.trim(), false)
        }}
      >
        <input
          type="text"
          aria-label="Task description"
          placeholder="Describe the tool you need, e.g. 'parse an ISO-8601 duration string'"
          maxLength={2000}
          value={taskDescription}
          onChange={(event) => setTaskDescription(event.target.value)}
          readOnly={isRunning} // a disabled input would lose the keyboard focus
        />
        <button type="submit" disabled={isRunning || !taskDescription.trim()}>
          {isRunning ? 'Forging…' : 'Forge Tool'}
        </button>
      </form>

      <ol className="stage-tracker">
        {STAGES.map((stage) => {
          // If the connection is gone, nobody knows how the running stage ended.
          const status = run.stages[stage] === 'running' && !isRunning ? 'pending' : run.stages[stage]
          return (
            <li key={stage} className={`stage-pill ${status}`} title={status}>
              {STAGE_LABELS[stage]}
            </li>
          )
        })}
      </ol>

      <div className="forge-meta-row">
        {run.mode !== 'pending' && (
          <span className={`badge ${run.mode === 'warm_start' ? 'badge-info' : 'badge-neutral'}`}>
            {run.mode === 'warm_start' ? 'Warm-Start' : 'Cold-Start'}
          </span>
        )}
        {run.mode === 'cold_start' && (
          <span className="badge badge-neutral">
            Attempt {run.attempt}/{run.maxAttempts}
          </span>
        )}
        {result && (
          <span className={`badge ${result.status === 'succeeded' ? 'badge-success' : 'badge-danger'}`}>
            {result.status === 'succeeded' ? 'Succeeded' : 'Failed'}
          </span>
        )}
      </div>

      <div aria-live="polite">
        {result && (
          <p className="run-result">
            {describeResult(result)}
            {result.status === 'succeeded' && result.execution_mode === 'warm_start' && !isRunning && (
              <button type="button" className="link-button" onClick={() => forge(lastTask, true)}>
                Build a new tool instead
              </button>
            )}
          </p>
        )}
        {error && <pre className="error-box">{error}</pre>}
      </div>

      {run.failures.length > 0 && (
        <ul className="failure-list">
          {run.failures.map(({ attempt, stage, message }) => (
            <li key={attempt}>
              <p>
                <strong>Attempt {attempt}</strong> failed at {STAGE_LABELS[stage]}.
                {attempt < run.attempt &&
                  (stage === 'synthesize' // the call itself failed, so there was no code to repair
                    ? ' Trying again.'
                    : ' The error went back to the Tool Architect for a new try.')}
              </p>
              <pre className="error-box">{message}</pre>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
