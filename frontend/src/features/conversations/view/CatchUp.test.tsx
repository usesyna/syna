import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { CatchUp } from './CatchUp'

beforeAll(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

const cite = (id: string, root: string | null = null) => ({
  message_id: id,
  conversation_id: 'c',
  thread_root_id: root,
})

function mount(...answers: Response[]) {
  const asked: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    expect(new URL(request.url).pathname).toBe('/api/v1/global-messages/conversations/c/catch-up')
    asked.push(await request.json())
    return answers.shift()
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = () => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <CatchUp
            anchor="c"
            since="m1"
            linkTo={(message) => `/to/${message.thread_root_id ?? '-'}/${message.id}`}
          />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>
  )
  return { asked, view, ...render(view()) }
}

it('asks only when told to, leads to each message and keeps the answer', async () => {
  const { asked, view, unmount } = mount(
    Response.json({
      state: 'ready',
      messages: 9,
      points: [
        { text: 'Sam asks for the budget.', for_you: true, cites: [cite('m2', 'm1'), cite('m3')] },
        { text: 'They ship on Monday.', for_you: false, cites: [cite('m4')] },
      ],
    }),
  )
  expect(asked).toEqual([])
  fireEvent.click(screen.getByRole('button', { name: 'What did I miss?' }))
  const first = await screen.findByRole('link', { name: 'For you: Sam asks for the budget.' })
  expect(first).toHaveAttribute('href', '/to/m1/m2')
  expect(screen.getByRole('link', { name: 'They ship on Monday.' })).toHaveAttribute(
    'href',
    '/to/-/m4',
  )
  expect(screen.getByText('Only you can see this')).toBeVisible()
  expect(asked).toEqual([{ since: 'm1', language: 'en' }])

  // The row leaves the page while the person scrolls: the answer is still there on return.
  unmount()
  render(view())
  expect(screen.getAllByRole('link')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryAllByRole('link')).toEqual([])
  fireEvent.click(screen.getByRole('button', { name: 'What did I miss?' }))
  expect(screen.getAllByRole('link')).toHaveLength(2)
  expect(asked).toHaveLength(1)
})

it('says why there is no answer and tries again', async () => {
  const { asked } = mount(
    Response.json({ state: 'failed', messages: 0, points: [] }),
    Response.json({ state: 'limited', messages: 0, points: [] }),
  )
  fireEvent.click(screen.getByRole('button', { name: 'What did I miss?' }))
  expect(await screen.findByText(/couldn't sum this up/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText(/above the level the workspace sends/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
  expect(asked).toHaveLength(2)
})
