import type { Skill } from '../types'

interface SkillTableProps {
  skills: Skill[]
  onApprove: (toolName: string) => void
  onUnload: (toolName: string) => void
  onInspect: (skill: Skill) => void
}

export function SkillTable({ skills, onApprove, onUnload, onInspect }: SkillTableProps) {
  return (
    <section className="panel">
      <h2>Skill Registry</h2>

      {skills.length === 0 ? (
        <p className="empty-state">No skills forged yet. Run the forge above to synthesize one.</p>
      ) : (
        <div className="table-scroll">
          <table className="skill-table">
            <thead>
              <tr>
                <th>Tool Name</th>
                <th>Description</th>
                <th>Lease</th>
                <th>Usage</th>
                <th>Live</th>
                <th>Trust</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {skills.map((skill) => (
                <tr key={skill.tool_name}>
                  <td className="mono">{skill.tool_name}</td>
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
                    <span className={`live-dot ${skill.live ? 'live-on' : 'live-off'}`} />
                  </td>
                  <td>
                    <span className={`badge ${skill.approved ? 'badge-success' : 'badge-warning'}`}>
                      {skill.approved ? 'Trusted' : 'Pending HITL'}
                    </span>
                  </td>
                  <td className="actions-cell">
                    <button
                      type="button"
                      onClick={() => onApprove(skill.tool_name)}
                      disabled={skill.approved}
                    >
                      Approve
                    </button>
                    <button type="button" onClick={() => onInspect(skill)}>
                      Inspect Code
                    </button>
                    <button
                      type="button"
                      className="danger"
                      onClick={() => onUnload(skill.tool_name)}
                      disabled={!skill.live}
                    >
                      Unload
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
