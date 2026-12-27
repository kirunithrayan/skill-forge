import assert from 'node:assert/strict'
import { afterEach, mock, test } from 'node:test'
import { errorText, getSkills, streamForge } from '../src/api.ts'
import type { ForgeEvent } from '../src/types.ts'

afterEach(() => mock.restoreAll())

const DONE = 'data: {"type":"done","status":"succeeded"}\n\n'

function answerWith(body: string, status = 200) {
  mock.method(globalThis, 'fetch', async () => new Response(body, { status }))
}

test('explains what went wrong in words', () => {
  assert.equal(errorText(404, '{"detail":"Skill \'x\' not found"}'), "Skill 'x' not found")
  assert.equal(errorText(422, '{"detail":[{"msg":"too long"}]}'), 'too long')
  assert.match(errorText(502, ''), /Cannot reach the backend/) // the dev server, backend not running
  assert.match(errorText(500, 'Internal Server Error'), /internal error/)
  assert.equal(errorText(404, '<html>'), 'The request failed (HTTP 404).')
})

test('says so when the backend cannot be reached at all', async () => {
  mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('Failed to fetch')
  })
  await assert.rejects(getSkills(), /Cannot reach the backend/)
})

test('reports every event of a forge', async () => {
  answerWith(': ping\n\n' + DONE)
  const events: ForgeEvent[] = []
  await streamForge('task', false, (event) => events.push(event))
  assert.deepEqual(events.map((event) => event.type), ['done'])
})

test('a stream that ends without a result counts as a lost connection', async () => {
  answerWith('data: {"type":"stage","node":"lookup"}\n\n')
  await assert.rejects(streamForge('task', false, () => {}), /Lost the connection/)
})
