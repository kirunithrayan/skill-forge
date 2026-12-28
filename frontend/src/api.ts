import { readSseData } from './sse.ts'
import type { ForgeEvent, Skill } from './types.ts'

const BACKEND_DOWN = 'Cannot reach the backend. Is it running on port 8000?'
const CONNECTION_LOST =
  'Lost the connection to the backend. If it is still running, the forge may finish in the background.'

// The backend sends something at least every 15 seconds, if only a keep-alive.
const IDLE_TIMEOUT_MS = 40_000

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    throw new Error(BACKEND_DOWN)
  }
  if (!response.ok) throw new Error(errorText(response.status, await response.text()))
  return response
}

/** Turns an error response into a sentence for the user. */
export function errorText(status: number, body: string): string {
  try {
    const detail: unknown = JSON.parse(body).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) return detail.map((problem) => problem.msg).join('; ')
  } catch {
    // Not JSON, so it does not come from one of our own endpoints.
  }
  if (body === 'Internal Server Error') {
    return 'The backend ran into an internal error. Its terminal shows the details.'
  }
  // The dev server answers for a backend that is not there.
  return status >= 500 ? BACKEND_DOWN : `The request failed (HTTP ${status}).`
}

export async function getArchitect(): Promise<string> {
  return (await (await request('/api/health')).json()).architect
}

export async function getSkills(): Promise<Skill[]> {
  return (await request('/api/skills')).json()
}

/** Approves exactly the version of a skill that is on the screen, and makes sure that it is live. */
export async function approveSkill(skill: Skill): Promise<void> {
  const version = new URLSearchParams({ skill_id: skill.skill_id })
  await request(`/api/skills/${encodeURIComponent(skill.tool_name)}/approve?${version}`, { method: 'POST' })
}

export async function unloadSkill(skill: Skill): Promise<void> {
  await request(`/api/skills/${encodeURIComponent(skill.tool_name)}`, { method: 'DELETE' })
}

export async function streamForge(
  taskDescription: string,
  forceNew: boolean,
  onEvent: (event: ForgeEvent) => void,
): Promise<void> {
  const response = await request('/api/forge/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_description: taskDescription, force_new: forceNew }),
  })
  if (!response.body) throw new Error(CONNECTION_LOST)

  let finished = false
  try {
    for await (const data of readSseData(response.body, IDLE_TIMEOUT_MS)) {
      const event = JSON.parse(data) as ForgeEvent
      onEvent(event)
      finished = event.type === 'done'
    }
  } catch {
    // The stream broke off or went silent; `finished` tells whether that matters.
  }
  if (!finished) throw new Error(CONNECTION_LOST)
}
