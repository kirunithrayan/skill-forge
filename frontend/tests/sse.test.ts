import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readSseData } from '../src/sse.ts'

function streamOf(...chunks: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(typeof chunk === 'string' ? encoder.encode(chunk) : chunk)
      }
      controller.close()
    },
  })
}

async function read(stream: ReadableStream<Uint8Array>, idleTimeoutMs = 1000): Promise<string[]> {
  const messages: string[] = []
  for await (const data of readSseData(stream, idleTimeoutMs)) messages.push(data)
  return messages
}

test('reads one message after the other', async () => {
  assert.deepEqual(await read(streamOf('data: {"a":1}\n\ndata: {"a":2}\n\n')), ['{"a":1}', '{"a":2}'])
})

test('ignores the keep-alive that FastAPI sends after 15 quiet seconds', async () => {
  assert.deepEqual(await read(streamOf('data: 1\n\n', ': ping\n\n', 'data: 2\n\n')), ['1', '2'])
  assert.deepEqual(await read(streamOf(': ping\ndata: 1\n\n')), ['1'])
})

test('copes with messages that arrive in pieces, down to single bytes', async () => {
  const bytes = new TextEncoder().encode('data: "Zürich ✓"\r\n\r\ndata: 2\n\n')
  const pieces = Array.from(bytes, (byte) => Uint8Array.of(byte))
  assert.deepEqual(await read(streamOf(...pieces)), ['"Zürich ✓"', '2'])
})

test('accepts Windows line endings, a missing space and data on several lines', async () => {
  assert.deepEqual(await read(streamOf('event: x\r\ndata:1\r\n\r\ndata: 2\ndata: 3\n\n')), ['1', '2\n3'])
})

test('drops a message that was cut off', async () => {
  assert.deepEqual(await read(streamOf('data: 1\n\ndata: {"a"')), ['1'])
})

test('gives up when the backend goes silent', async () => {
  let cancelled = false
  const silent = new ReadableStream<Uint8Array>({
    cancel() {
      cancelled = true
    },
  })
  await assert.rejects(read(silent, 20), /no data for 0.02 seconds/)
  assert.equal(cancelled, true)
})
