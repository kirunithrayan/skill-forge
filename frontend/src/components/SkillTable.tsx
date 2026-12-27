import { Fragment } from 'react'
import type { Skill } from '../types'

interface SkillTableProps {
  skills: Skill[]
  onApprove: (toolName: string) => void
  onUnload: (toolName: string) => void
  onInspect: (toolName: string) => void
}

/** Lets a long name continue on the next line after an underscore, not in the middle of a word. */
function ToolName({ name }: { name: string }) {
  return name.split('_').map((word, index) => (
    <Fragment key={index}>
      {index > 0 && (
        <>
          _<wbr />
        </>
      )}
      {word}
    </Fragment>
  ))
}

export function SkillTable({ skills, onApprove, onUnload, onInspect }: SkillTableProps) {
  if (skills.length === 0) {
    return (
      <p className="empty-state">No skills forged yet. Run the forge above to synthesize one.</p>
    )
  }

  return (
    <div className="table-scroll">
      <table className="skill-table">
        <thead>
          <tr>
            <th>Tool Name</th>
            <th>Description</th>
            <th>Lease</th>
            <th title="How often the tool was reused from memory">Usage</th>
            <th>Live</th>
            <th>Trust</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {skills.map((skill) => (
            <tr key={skill.tool_name}>
              <td className="mono name-cell">
                <ToolName name={skill.tool_name} />
              </td>
              <td className="description-cell">{skill.description}</td>
              <td>
                <span
                  className={`badge ${skill.capability_lease === 'network_read' ? 'badge-warning' : 'badge-neutral'}`}
                >
                  {skill.capability_lease}
                </span>
              </td>
              <td>{skill.usage_count}</td>
              <td>
                <span
                  className={`live-dot ${skill.live ? 'live-on' : 'live-off'}`}
                  role="img"
                  aria-label={skill.live ? 'Live' : 'Not live'}
                  title={skill.live ? 'Live on the MCP server' : 'Saved in memory, but not live'}
                />
              </td>
              <td>
                <span className={`badge ${skill.approved ? 'badge-success' : 'badge-warning'}`}>
                  {skill.approved ? 'Trusted' : 'Pending HITL'}
                </span>
              </td>
              <td>
                <div className="actions">
                  <button
                    type="button"
                    onClick={() => onApprove(skill.tool_name)}
                    disabled={skill.approved && skill.live}
                  >
                    {skill.approved && !skill.live ? 'Load' : 'Approve'}
                  </button>
                  <button type="button" onClick={() => onInspect(skill.tool_name)}>
                    Inspect Code
                  </button>
                  <button
                    type="button"
                    className="danger"
                    onClick={() => onUnload(skill.tool_name)}
                    disabled={!skill.live}
                    title="Take the tool off the live server. It stays in memory, so it comes back when it is needed again or after a restart."
                  >
                    Unload
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
