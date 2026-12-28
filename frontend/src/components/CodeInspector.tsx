import { useEffect, useRef } from 'react'
import type { Skill } from '../types'

interface CodeInspectorProps {
  skill: Skill | null | undefined
  /** The tool was rebuilt after its code was opened here. */
  isOutdated: boolean
  /** A new object for every click on "Inspect Code", even on the same tool. */
  click: object | null
}

export function CodeInspector({ skill, isOutdated, click }: CodeInspectorProps) {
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
          {isOutdated && (
            <p role="status">This tool was rebuilt since. Click “Inspect Code” again to read the new version.</p>
          )}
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
