import { useEffect, useRef } from 'react'
import type { Skill } from '../types'

interface CodeInspectorProps {
  skill: Skill | null
  /** A new object for every click on "Inspect Code", even on the same tool. */
  click: object | null
}

export function CodeInspector({ skill, click }: CodeInspectorProps) {
  const panel = useRef<HTMLElement>(null)

  useEffect(() => {
    if (click) panel.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [click])

  return (
    <section className="panel" ref={panel}>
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
