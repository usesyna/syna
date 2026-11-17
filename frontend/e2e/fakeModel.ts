/**
 * A tiny OpenAI-compatible chat server for the end-to-end suite: no real
 * provider is ever called. Like backend/tests/ask_support.py, it answers by
 * repeating the sources it was given, each with its citation, so the answer is
 * predictable from what was retrieved. Tests switch its behaviour on the fly.
 *
 * Standalone, for local checks: node e2e/fakeModel.ts 8067
 */
import { createServer } from 'node:http'
import type { Server } from 'node:http'
import type { AddressInfo } from 'node:net'

export interface FakeModel {
  /** `answer`: cite every source; `not_covered`: say the sources are not enough; `fail`: break midway. */
  mode: 'answer' | 'not_covered' | 'fail'
  /** The standalone query of a follow-up; null: the question as it is. */
  rewrite: string | null
  /** Pause between streamed pieces, so that streaming can be seen. */
  delayMs: number
  url: string
  close: () => Promise<void>
}

const SOURCE = /<source-(\w+) number="(\d+)">\nTitle: (.*?)\n.*?\n\n([\s\S]*?)\n<\/source-\1>/g
const QUESTION = /<question-\w+>\n([\s\S]*?)\n<\/question-\w+>/g

interface ChatBody {
  model: string
  stream?: boolean
  messages: { role: string; content: string }[]
}

function firstSentence(text: string): string {
  const clean = text
    .replace(/[*_`#>]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  const end = clean.search(/[.!?](\s|$)/)
  return end === -1 ? clean : clean.slice(0, end)
}

function reply(fake: FakeModel, body: ChatBody): string {
  const prompt = body.messages.at(-1)?.content ?? ''
  if (body.model.endsWith('fast')) {
    const questions = [...prompt.matchAll(QUESTION)].map((match) => match[1] ?? '')
    return fake.rewrite ?? questions.at(-1) ?? ''
  }
  if (fake.mode === 'not_covered') return '[NOT_COVERED]'
  const sources = [...prompt.matchAll(SOURCE)]
  if (!sources.length) return '[NOT_COVERED]'
  return sources
    .slice(0, 3)
    .map((match) => `${firstSentence(match[4] ?? '')} [${match[2]}].`)
    .join(' ')
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

export async function startFakeModel(port = 0): Promise<FakeModel> {
  const fake: FakeModel = {
    mode: 'answer',
    rewrite: null,
    delayMs: 25,
    url: '',
    close: async () => {},
  }
  const server: Server = createServer((request, response) => {
    let raw = ''
    request.on('data', (chunk: Buffer) => (raw += chunk.toString()))
    request.on('end', () => {
      void (async () => {
        if (request.url === '/control') {
          // Standalone use: switch the behaviour from outside.
          Object.assign(fake, JSON.parse(raw || '{}'))
          response.end('ok')
          return
        }
        const body = JSON.parse(raw || '{}') as ChatBody
        const text = reply(fake, body)
        const base = { id: 'c1', created: 1, model: body.model }
        const usage = { prompt_tokens: 100, completion_tokens: 20, total_tokens: 120 }
        if (!body.stream) {
          response.writeHead(200, { 'content-type': 'application/json' })
          response.end(
            JSON.stringify({
              ...base,
              object: 'chat.completion',
              choices: [
                { index: 0, message: { role: 'assistant', content: text }, finish_reason: 'stop' },
              ],
              usage,
            }),
          )
          return
        }
        response.writeHead(200, { 'content-type': 'text/event-stream' })
        const send = (event: unknown) => response.write(`data: ${JSON.stringify(event)}\n\n`)
        const chunk = { ...base, object: 'chat.completion.chunk' }
        const pieces = text.match(/.{1,6}/gs) ?? []
        for (const [index, piece] of pieces.entries()) {
          if (fake.mode === 'fail' && index === Math.floor(pieces.length / 2)) {
            send({ error: { message: 'overloaded', type: 'server_error' } })
            response.end()
            return
          }
          send({
            ...chunk,
            choices: [{ index: 0, delta: { content: piece }, finish_reason: null }],
          })
          await sleep(fake.delayMs)
        }
        send({ ...chunk, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })
        send({ ...chunk, choices: [], usage })
        response.end('data: [DONE]\n\n')
      })()
    })
  })
  await new Promise<void>((resolve) => server.listen(port, '127.0.0.1', resolve))
  fake.url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`
  fake.close = () => new Promise((resolve) => server.close(() => resolve()))
  return fake
}

if (import.meta.url === `file://${process.argv[1]}`) {
  void startFakeModel(Number(process.argv[2] ?? 8067)).then((fake) =>
    console.log(`Fake model on ${fake.url}`),
  )
}
