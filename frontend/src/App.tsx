import { useCallback, useEffect, useState } from 'react'
import './App.css'
import { approveSkill, deleteSkill, getSkills } from './api'
import { CodeInspector } from './components/CodeInspector'
import { ForgeRunner } from './components/ForgeRunner'
import { SkillTable } from './components/SkillTable'
import type { Skill } from './types'

function App() {
  const [skills, setSkills] = useState<Skill[]>([])
  const [selectedSkill, setSelectedSkill] = useState<Skill | null>(null)

  const refreshSkills = useCallback(async () => {
    const latest = await getSkills()
    setSkills(latest)
    setSelectedSkill((current) =>
      current ? latest.find((s) => s.tool_name === current.tool_name) ?? null : null,
    )
  }, [])

  const [architect, setArchitect] = useState<string | null>(null)

  useEffect(() => {
    refreshSkills()
    fetch('/api/health')
      .then((res) => res.json())
      .then((body) => setArchitect(body.architect ?? null))
      .catch(() => setArchitect(null))
  }, [refreshSkills])

  const handleApprove = async (toolName: string) => {
    await approveSkill(toolName)
    await refreshSkills()
  }

  const handleUnload = async (toolName: string) => {
    await deleteSkill(toolName)
    await refreshSkills()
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

      <ForgeRunner onForgeComplete={refreshSkills} />

      <div className="dashboard-split">
        <SkillTable
          skills={skills}
          onApprove={handleApprove}
          onUnload={handleUnload}
          onInspect={setSelectedSkill}
        />
        <CodeInspector skill={selectedSkill} />
      </div>
    </div>
  )
}

export default App
