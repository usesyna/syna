import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { Message } from '../api'
import { Translation } from './Translation'

vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', role: 'editor' }),
}))
vi.mock('./MessageBody', () => ({ MessageBody: ({ body }: { body: string }) => <p>{body}</p> }))

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(...answers: object[]) {
  const asked: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      asked.push(await (input as Request).json())
      return Response.json(answers.shift())
    }),
  )
  const close = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <Translation message={{ id: 'm1', body: 'Ciao' } as Message} me="u1" onClose={close} />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { asked, close }
}

it('shows the message in the language of the reader and can be hidden', async () => {
  const { asked, close } = show({ state: 'ready', text: 'Hello' })
  expect(await screen.findByText('Hello')).toBeVisible()
  expect(asked).toEqual([{ language: 'en' }])
  await userEvent.click(screen.getByRole('button', { name: 'Hide the translation' }))
  expect(close).toHaveBeenCalled()
})

it('says why there is no translation and tries again after a failure', async () => {
  show({ state: 'failed', text: '' }, { state: 'limited', text: '' })
  await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
  expect(await screen.findByText(/above the level/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
})
