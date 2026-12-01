import type { ForgeEvent, Skill } from './types'

export async function getSkills(): Promise<Skill[]> {
  const res = await fetch('/api/skills')
  if (!res.ok) throw new Error('Failed to load skills')
  return res.json()
}

export async function approveSkill(toolName: string): Promise<Skill> {
  const res = await fetch(`/api/skills/${encodeURIComponent(toolName)}/approve`, {
    method: 'POST',
  })
  if (!res.ok) throw new Error('Failed to approve skill')
  return res.json()
}

export async function deleteSkill(
  toolName: string,
): Promise<{ tool_name: string; unloaded: boolean }> {
  const res = await fetch(`/api/skills/${encodeURIComponent(toolName)}`, {
    method: 'DELETE',
  })
  if (!res.ok) throw new Error('Failed to unload skill')
  return res.json()
}

export async function streamForge(
  taskDescription: string,
  onEvent: (event: ForgeEvent) => void,
): Promise<void> {
  const response = await fetch('/api/forge/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_description: taskDescription }),
  })
  if (!response.ok || !response.body) {
    throw new Error(`Forge request failed: ${response.status}`)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const chunk = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      const line = chunk.startsWith('data: ') ? chunk.slice(6) : chunk
      if (line.trim()) {
        onEvent(JSON.parse(line) as ForgeEvent)
      }
      boundary = buffer.indexOf('\n\n')
    }
  }
}
