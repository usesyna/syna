import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { PeopleDirectory } from '../people'
import { ConversationFiles } from './ConversationFiles'

afterEach(() => vi.unstubAllGlobals())

it('keeps the files of two workspaces in order while more are loaded', async () => {
  await i18n.changeLanguage('en')
  const file = (name: string, day: string) => ({
    file: { id: name, file_name: name, mime_type: 'text/plain', size_bytes: 1 },
    author_id: 'ada',
    message_id: name,
    thread_root_id: null,
    created_at: `2026-12-${day}T10:00:00Z`,
  })
  vi.stubGlobal('fetch', (request: Request) => {
    const url = new URL(request.url)
    const later = url.searchParams.get('offset') !== '0'
    const page = url.pathname.includes('/a/')
      ? later
        ? { items: [file('a2', '10')], has_more: false }
        : { items: [file('a1', '20')], has_more: true }
      : { items: [file('b1', '22'), file('b2', '05')], has_more: false }
    return Promise.resolve(Response.json(page))
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <ConversationFiles
            anchor="a"
            sourceIds={['a', 'b']}
            people={{ me: 'ada', name: () => 'Ada' } as unknown as PeopleDirectory}
            onClose={() => {}}
          />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const names = () => screen.getAllByRole('link').map((link) => link.textContent)
  await screen.findByText('a1')
  expect(names()).toEqual(['b1', 'a1'])
  expect(screen.getByRole('link', { name: 'b1' }).getAttribute('href')).toContain('/b/')
  fireEvent.click(screen.getByRole('button', { name: /more/i }))
  await waitFor(() => expect(names()).toEqual(['b1', 'a1', 'a2', 'b2']))
  client.clear()
})
