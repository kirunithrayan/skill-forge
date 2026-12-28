import { useCallback, useEffect, useState } from 'react'
import './App.css'
import { approveSkill, BACKEND_DOWN, getArchitect, getSkills, unloadSkill } from './api'
import { CodeInspector } from './components/CodeInspector'
import { ForgeRunner } from './components/ForgeRunner'
import { SkillTable } from './components/SkillTable'
import type { Skill } from './types'

const REFRESH_MS = 3000

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function App() {
  const [architect, setArchitect] = useState<string | null>(null)
  const [skills, setSkills] = useState<Skill[] | null>(null) // null: not loaded yet
  const [inspected, setInspected] = useState<Skill | null>(null) // the version that was opened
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

  // Keep asking: the backend may be restarted in the other mode, or another tab may forge a tool.
  useEffect(() => {
    refresh()
    const timer = setInterval(refresh, REFRESH_MS)
    return () => clearInterval(timer)
  }, [refresh])

  const isDisconnected = loadError !== null

  const act = async (action: (skill: Skill) => Promise<void>, skill: Skill) => {
    setActionError(null)
    try {
      await action(skill)
    } catch (error) {
      setActionError(messageOf(error))
    }
    await refresh()
  }

  const current = skills?.find((skill) => skill.tool_name === inspected?.tool_name)

  // An approval counts for the code that was read. If the tool was rebuilt since then, the backend refuses it.
  const versionRead = (skill: Skill) => (inspected?.tool_name === skill.tool_name ? inspected : skill)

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

      <ForgeRunner onForgeComplete={refresh} isDisconnected={isDisconnected} />

      <section className="panel">
        <h2>Skill Registry</h2>
        {actionError && (isDisconnected || actionError !== BACKEND_DOWN) && (
          <pre className="error-box">{actionError}</pre>
        )}
        {skills ? (
          <SkillTable
            skills={skills}
            onApprove={(skill) => act(approveSkill, versionRead(skill))}
            onUnload={(skill) => act(unloadSkill, skill)}
            onInspect={(skill) => setInspected({ ...skill })} // a new object for every click
          />
        ) : (
          <p className="empty-state">Waiting for the backend…</p>
        )}
      </section>

      <CodeInspector
        skill={current && inspected}
        isOutdated={current?.skill_id !== inspected?.skill_id}
        click={inspected}
      />
    </div>
  )
}

export default App
