import { useCallback, useEffect, useState } from 'react'
import './App.css'
import { approveSkill, getArchitect, getSkills, unloadSkill } from './api'
import { CodeInspector } from './components/CodeInspector'
import { ForgeRunner } from './components/ForgeRunner'
import { SkillTable } from './components/SkillTable'
import type { Skill } from './types'

const RETRY_MS = 3000

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function App() {
  const [architect, setArchitect] = useState<string | null>(null)
  const [skills, setSkills] = useState<Skill[] | null>(null) // null: not loaded yet
  const [inspected, setInspected] = useState<{ toolName: string } | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const refresh = useCallback(
    () =>
      Promise.all([getArchitect(), getSkills()]).then(
        ([mode, latest]) => {
          setArchitect(mode)
          setSkills(latest)
          setLoadError(null)
        },
        (error) => setLoadError(messageOf(error)),
      ),
    [],
  )

  // Load at the start. While the backend is away, keep trying until it is back.
  const isDisconnected = loadError !== null
  useEffect(() => {
    refresh()
    if (!isDisconnected) return
    const timer = setInterval(refresh, RETRY_MS)
    return () => clearInterval(timer)
  }, [refresh, isDisconnected])

  const act = async (action: (toolName: string) => Promise<void>, toolName: string) => {
    setActionError(null)
    try {
      await action(toolName)
    } catch (error) {
      setActionError(messageOf(error))
    }
    await refresh()
  }

  return (
    <div className="dashboard">
      <header className="dashboard-header">
        <h1>
          Skill Forge
          {architect && (
            <span className={`mode-badge mode-${architect}`}>
              {architect === 'offline' ? 'Offline mode: deterministic architect' : 'Live: Gemini'}
            </span>
          )}
        </h1>
        <p>Self-evolving MCP tool synthesis — live pipeline &amp; HITL control</p>
      </header>

      {loadError && (
        <p className="connection-banner" role="alert">
          {loadError} Trying again every few seconds…
        </p>
      )}

      <ForgeRunner onForgeComplete={refresh} />

      <section className="panel">
        <h2>Skill Registry</h2>
        {actionError && <pre className="error-box">{actionError}</pre>}
        {skills ? (
          <SkillTable
            skills={skills}
            onApprove={(toolName) => act(approveSkill, toolName)}
            onUnload={(toolName) => act(unloadSkill, toolName)}
            onInspect={(toolName) => setInspected({ toolName })}
          />
        ) : (
          <p className="empty-state">Waiting for the backend…</p>
        )}
      </section>

      <CodeInspector
        skill={skills?.find((skill) => skill.tool_name === inspected?.toolName) ?? null}
        click={inspected}
      />
    </div>
  )
}

export default App
