import { QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createQueryClient } from '@/app/providers'
import { CaptureForm } from './CaptureForm'

const { sendCapture, mayKeep } = vi.hoisted(() => ({ sendCapture: vi.fn(), mayKeep: vi.fn() }))
vi.mock('@/features/app/waiting', async (original) => ({
  ...(await original<typeof import('@/features/app/waiting')>()),
  sendCapture,
}))
vi.mock('@/lib/offline', async (original) => ({
  ...(await original<typeof import('@/lib/offline')>()),
  mayKeep,
}))
vi.mock('@/api/upload', () => ({
  postForm: (path: string, body: FormData) => {
    sent.push({ path, body })
    return upload()
  },
}))

const sent: { path: string; body: unknown }[] = []
let answers: (() => Response)[] = []
const saved = () => Promise.resolve<unknown>({ id: 'c1', files: [] })
let upload = saved
let record: {
  begin?: object | null
  onRecorded: (file: File) => void
  onRecording?: (on: boolean) => void
}

vi.mock('@/features/conversations/composer/VoiceButton', () => ({
  VoiceButton: (props: typeof record & { start: (go: () => void, off: boolean) => ReactNode }) => {
    record = props
    return props.start(() => {}, false)
  },
}))

beforeEach(() => {
  sent.length = 0
  answers = []
  upload = saved
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname
    if (path.endsWith('/instance')) return Response.json({}, { status: 503 })
    sent.push({ path, body: await request.json() })
    return (answers.shift() ?? (() => Response.json({ id: 'c1', files: [] }, { status: 201 })))()
  })
  URL.createObjectURL = () => 'blob:picture'
  URL.revokeObjectURL = () => {}
})
afterEach(() => vi.unstubAllGlobals())

function show() {
  const onSaved = vi.fn()
  const { container } = render(
    <QueryClientProvider client={createQueryClient()}>
      <CaptureForm onSaved={onSaved} />
    </QueryClientProvider>,
  )
  const input = container.querySelector('input[type=file]')!
  return { onSaved, choose: (...files: File[]) => fireEvent.change(input, { target: { files } }) }
}

const save = () => screen.getByRole('button', { name: /Save to inbox/ })
const attemptOf = (body: unknown) =>
  body instanceof FormData ? body.get('attempt_id') : (body as { attempt_id: string }).attempt_id

it('tries again with the same attempt, and with another once something changed', async () => {
  const { onSaved } = show()
  answers = [() => Response.json({}, { status: 503 }), () => Response.json({}, { status: 503 })]
  await userEvent.type(screen.getByLabelText('Note'), 'Keep this')
  for (const count of [1, 2]) {
    await userEvent.click(save())
    await waitFor(() => expect(sent).toHaveLength(count))
    await waitFor(() => expect(save()).toBeEnabled())
  }
  expect(attemptOf(sent[0]!.body)).toBe(attemptOf(sent[1]!.body))
  await userEvent.type(screen.getByLabelText('Note'), '!')
  await userEvent.click(save())
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect(attemptOf(sent[2]!.body)).not.toBe(attemptOf(sent[0]!.body))
})

it('sends a file on its own, and one that is too large is said', async () => {
  const { onSaved, choose } = show()
  expect(save()).toBeDisabled()
  choose(new File([new Uint8Array(26 << 20)], 'large.bin'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Each file can be at most 25 MB')
  choose(new File(['van'], 'van.png', { type: 'image/png' }))
  expect(await screen.findByText('van.png')).toBeVisible()
  await userEvent.click(save())
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect(sent[0]!.path).toBe('/api/v1/capture/files')
  expect((sent[0]!.body as FormData).getAll('files')).toHaveLength(1)
})

it('is done when an earlier try had arrived and was filed since', async () => {
  const { onSaved } = show()
  answers = [() => Response.json({ code: 'capture.already_taken' }, { status: 409 })]
  await userEvent.type(screen.getByLabelText('Note'), 'Keep this')
  await userEvent.click(save())
  await waitFor(() => expect(onSaved.mock.calls[0]?.[0]).toBeNull())
})

const files = (count: number, size = 1) =>
  Array.from({ length: count }, (_, index) => {
    const file = new File(['x'], `${index}.png`, { type: 'image/png' })
    Object.defineProperty(file, 'size', { value: size })
    return file
  })
const voice = () => new File(['said'], 'voice-09-05-12.webm', { type: 'audio/webm' })

it('keeps the place of a recording from when it starts', async () => {
  const { choose } = show()
  choose(...files(9))
  act(() => record.onRecording!(true))
  // Pasted meanwhile: there would be no room left for the voice.
  fireEvent.paste(screen.getByLabelText('Note'), { clipboardData: { files: files(1) } })
  act(() => {
    record.onRecorded(voice())
    record.onRecording!(false)
  })
  expect(await screen.findByText(/^Voice note, 9:05.AM$/)).toBeVisible()
  expect(screen.getAllByRole('listitem')).toHaveLength(10)
  expect(screen.getByRole('button', { name: 'Voice' })).toBeDisabled()
})

it('calls a recording by its time', async () => {
  const { onSaved } = show()
  act(() => record.onRecorded(voice()))
  await userEvent.click(save())
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect((sent[0]!.body as FormData).get('title')).toMatch(/^Voice note, 9:05.AM$/)
})

it('changes nothing while it is being sent', async () => {
  const { choose, onSaved } = show()
  choose(...files(1))
  let arrive: (saved: unknown) => void = () => {}
  upload = () => new Promise((resolve) => (arrive = resolve))
  await userEvent.click(save())
  await waitFor(() => expect(screen.getByLabelText('Note')).toBeDisabled())
  expect(screen.getByRole('button', { name: 'Remove 0.png' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Voice' })).toBeDisabled()
  arrive({ id: 'c1', files: [] })
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
})

it('says when the files are too much together, before sending them', async () => {
  const { choose } = show()
  choose(...files(5, 21 << 20))
  expect(await screen.findByRole('alert')).toHaveTextContent('at most 100 MB')
  expect(save()).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Remove 0.png' }))
  expect(save()).toBeEnabled()
})

it('opens the camera or records for who came from a widget, without the keyboard', () => {
  const press = vi.fn(() => Promise.resolve())
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: true,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  vi.stubGlobal('Capacitor', { Plugins: { Phone: { press } } })
  const form = (what: 'photo' | 'voice') => (
    <QueryClientProvider client={createQueryClient()}>
      <CaptureForm onSaved={() => {}} begin={{ what }} />
    </QueryClientProvider>
  )
  const { rerender } = render(form('photo'))
  expect(screen.getByRole('button', { name: 'Photo' })).toHaveFocus()
  expect(press).toHaveBeenCalledOnce()
  // The camera itself, not what has the focus by then.
  const id = (press.mock.calls[0] as unknown as [{ id: string }])[0].id
  expect(document.getElementById(id)).toHaveAttribute('capture')
  expect(document.getElementById(id)).toBeEnabled()
  expect(record.begin).toBeNull()
  rerender(form('voice'))
  expect(press).toHaveBeenCalledOnce()
  expect(record.begin).toEqual({ what: 'voice' })
})

it('is saved on the phone first in the app, which knows when the form was closed', async () => {
  mayKeep.mockReturnValue(true)
  let settle: (value: string) => void = () => {}
  sendCapture.mockReturnValue(new Promise((resolve) => (settle = resolve)))
  const onWaiting = vi.fn()
  const { unmount } = render(
    <QueryClientProvider client={createQueryClient()}>
      <CaptureForm onSaved={() => {}} onWaiting={onWaiting} />
    </QueryClientProvider>,
  )
  await userEvent.type(screen.getByLabelText('Note'), 'Keep this')
  await userEvent.click(save())
  const [, body, , open] = sendCapture.mock.lastCall as [string, object, File[], () => boolean]
  expect(body).toMatchObject({ note: 'Keep this' })
  expect(sent).toEqual([])
  expect(open()).toBe(true)
  unmount()
  expect(open()).toBe(false)
  settle('waits')
  mayKeep.mockReturnValue(false)
})
