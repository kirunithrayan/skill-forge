/** Reads a Server-Sent Events stream and yields the data of each message.
 *
 * Lines starting with ":" are comments. FastAPI sends one every 15 seconds of silence
 * to keep the connection open, so they appear whenever the LLM thinks for longer.
 */
export async function* readSseData(
  stream: ReadableStream<Uint8Array>,
  idleTimeoutMs: number,
): AsyncGenerator<string> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    while (true) {
      const { done, value } = await withTimeout(reader.read(), idleTimeoutMs)
      if (done) return
      buffer += decoder.decode(value, { stream: true }).replaceAll('\r', '')

      const messages = buffer.split('\n\n')
      buffer = messages.pop() ?? '' // the last part is not complete yet
      for (const message of messages) {
        const data = message
          .split('\n')
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice('data:'.length).replace(/^ /, ''))
        if (data.length > 0) yield data.join('\n')
      }
    }
  } finally {
    reader.cancel().catch(() => {}) // also runs if the caller stops early
  }
}

async function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(`no data for ${ms / 1000} seconds`)), ms)
  })
  try {
    return await Promise.race([promise, timeout])
  } finally {
    clearTimeout(timer)
  }
}
