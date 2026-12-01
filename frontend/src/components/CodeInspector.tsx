import type { Skill } from '../types'

interface CodeInspectorProps {
  skill: Skill | null
}

export function CodeInspector({ skill }: CodeInspectorProps) {
  return (
    <section className="panel code-inspector">
      <h2>Code Inspector</h2>
      {skill ? (
        <>
          <p className="inspector-subtitle mono">{skill.tool_name}</p>
          <pre className="code-block">
            <code>{skill.source_code}</code>
          </pre>
        </>
      ) : (
        <p className="empty-state">Select a skill from the registry to view its verified source.</p>
      )}
    </section>
  )
}
