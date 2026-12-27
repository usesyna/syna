import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { createQueryClient } from '@/app/providers'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { InboxPage } from './InboxPage'

afterEach(() => vi.unstubAllGlobals())

const file = (id: string, name: string, content_type: string) => ({
  id,
  name,
  content_type,
  size_bytes: 9,
})

it('plays a recording without repeating the name of its file', async () => {
  const capture = {
    id: 'c1',
    url: null,
    title: 'Voice note, 9:05 AM',
    note: null,
    text: null,
    page_title: null,
    excerpt: '',
    fetch: { state: null, error: null },
    client: 'web',
    sender: null,
    files: [
      file('f1', 'voice-09-05-12.webm', 'audio/webm'),
      file('f2', 'interview.mp3', 'audio/mpeg'),
      file('f3', 'voice-09-05-12.pdf', 'application/pdf'),
    ],
    created_at: '2026-12-27T08:05:12Z',
    updated_at: '2026-12-27T08:05:12Z',
  }
  vi.stubGlobal('fetch', (request: Request) =>
    Promise.resolve(
      Response.json(new URL(request.url).pathname.endsWith('/capture/inbox') ? [capture] : {}),
    ),
  )
  render(
    <QueryClientProvider client={createQueryClient()}>
      <TooltipProvider>
        <MemoryRouter>
          <InboxPage />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Voice note, 9:05 AM')).toBeVisible()
  expect(screen.getAllByRole('button', { name: 'Listen' })).toHaveLength(2)
  expect(screen.queryByText('voice-09-05-12.webm')).toBeNull()
  expect(screen.getByText('interview.mp3')).toBeVisible()
  expect(screen.getByRole('link', { name: 'voice-09-05-12.pdf' })).toBeVisible()
})
