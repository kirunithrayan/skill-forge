import assert from 'node:assert/strict'
import { test } from 'node:test'
import { applyEvent, describeResult, finalError, NEW_RUN, type Run } from '../src/pipeline.ts'
import type { DoneEvent, ForgeEvent, Stage } from '../src/types.ts'

const started = (node: Stage, attempt = 1): ForgeEvent => ({
  type: 'stage_started',
  node,
  attempt,
  max_attempts: 3,
})

const ended = (node: Stage | 'fail', attempt = 1, error: string | null = null): ForgeEvent => ({
  type: 'stage',
  node,
  execution_mode: 'cold_start',
  attempt,
  max_attempts: 3,
  error_feedback: error,
})

const done = (changes: Partial<DoneEvent> = {}): DoneEvent => ({
  type: 'done',
  status: 'succeeded',
  execution_mode: 'cold_start',
  tool_name: 'slugify',
  match_score: null,
  attempt: 1,
  max_attempts: 3,
  loaded: true,
  error_feedback: null,
  ...changes,
})

const play = (...events: ForgeEvent[]): Run => events.reduce(applyEvent, NEW_RUN)

const passed = (...stages: Stage[]): ForgeEvent[] =>
  stages.flatMap((stage) => [started(stage), ended(stage)])

test('highlights the stage that is running, not the one that just ended', () => {
  const run = play(...passed('lookup', 'synthesize', 'security_gate'), started('sandbox'))
  assert.deepEqual(run.stages, {
    lookup: 'passed',
    synthesize: 'passed',
    security_gate: 'passed',
    sandbox: 'running',
    register: 'pending',
  })
})

test('a stage that rejects the code turns red', () => {
  const run = play(...passed('lookup', 'synthesize'), started('security_gate'), ended('security_gate', 1, 'import os'))
  assert.equal(run.stages.security_gate, 'failed')
  assert.deepEqual(run.failures, [{ attempt: 1, stage: 'security_gate', message: 'import os' }])
})

test('a retry starts with a clean row but keeps the reason for it', () => {
  const run = play(
    ...passed('lookup', 'synthesize'),
    started('security_gate'),
    ended('security_gate', 1, 'import os'),
    started('synthesize', 2),
  )
  assert.deepEqual(run.stages, {
    lookup: 'passed',
    synthesize: 'running',
    security_gate: 'pending',
    sandbox: 'pending',
    register: 'pending',
  })
  assert.equal(run.attempt, 2)
  assert.equal(run.failures.length, 1)
})

test('a run that fails for good ends at attempt 3 of 3', () => {
  const events = [1, 2, 3].flatMap((attempt) => [
    started('synthesize', attempt),
    ended('synthesize', attempt, `error ${attempt}`),
  ])
  const run = play(
    ...passed('lookup'),
    ...events,
    ended('fail', 3, 'error 3'),
    done({ status: 'failed', attempt: 3, tool_name: null, loaded: false, error_feedback: 'error 3' }),
  )
  assert.equal(run.attempt, 3)
  assert.equal(run.stages.synthesize, 'failed')
  assert.deepEqual(run.failures.map((failure) => failure.attempt), [1, 2, 3])
  assert.equal(finalError(run), null) // the list already shows it
  assert.equal(describeResult(run.result!), 'No tool was built: all 3 attempts failed.')
})

test('a warm start skips the other stages', () => {
  const run = play(
    started('lookup'),
    { ...ended('lookup'), execution_mode: 'warm_start' } as ForgeEvent,
    done({ execution_mode: 'warm_start', match_score: 0.934 }),
  )
  assert.equal(run.stages.lookup, 'passed')
  assert.equal(run.stages.sandbox, 'skipped')
  assert.equal(describeResult(run.result!), 'Reused slugify from memory (93% match). No LLM call was needed.')
})

test('an unexpected error is shown and marks the stage it happened in', () => {
  const run = play(
    ...passed('lookup', 'synthesize', 'security_gate'),
    started('sandbox'),
    done({ status: 'failed', tool_name: null, loaded: false, error_feedback: 'Unexpected error: boom' }),
  )
  assert.equal(run.stages.sandbox, 'failed')
  assert.equal(finalError(run), 'Unexpected error: boom')
  assert.equal(describeResult(run.result!), 'No tool was built: the run stopped at attempt 1 of 3.')
})

test('names the tool that was built', () => {
  assert.equal(describeResult(done({ attempt: 2 })), 'Built slugify on attempt 2 of 3. It is live now.')
})
