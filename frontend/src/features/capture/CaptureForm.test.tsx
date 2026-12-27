import { QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createQueryClient } from '@/app/providers'
import { CaptureForm } from './CaptureForm'

vi.mock('@/api/upload', () => ({
  postForm: (path: string, body: FormData) => {
    sent.push({ path, body })
    return Promise.resolve({ id: 'c1', files: [] })
  },
}))

const sent: { path: string; body: unknown }[] = []
let answers: (() => Response)[] = []

beforeEach(() => {
  sent.length = 0
  answers = []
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
