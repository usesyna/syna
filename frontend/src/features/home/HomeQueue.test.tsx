import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { HomeQueue, useHomeActions } from './HomeQueue'
import type { HomeItem } from './feed'

const workspace = { id: 'studio', name: 'Studio', slug: 'studio', kind: 'company' } as Workspace
function mention(id: string): HomeItem {
  return {
    kind: 'mention',
    from: 'conversation:c',
    id,
    at: '2026-11-21',
    title: 'Mention ' + id,
    href: '/w/studio',
    workspace,
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function Queue({ items }: { items: HomeItem[] }) {
  const actions = useHomeActions('ada')
  return (
    <HomeQueue items={items} userId="ada" expanded={false} onExpand={() => {}} actions={actions} />
  )
}

async function show(items: HomeItem[]) {
  await i18n.changeLanguage('en')
  const client = new QueryClient()
  client.setQueryData(['me'], { user: { name: 'Ada' }, workspaces: [workspace] })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Queue items={items} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('moves the queue selection, snoozes only the selected item, and restores it with undo', async () => {
  await show([mention('a'), mention('b')])
  fireEvent.keyDown(window, { key: 'j' })
  fireEvent.keyDown(window, { key: 's' })
  expect(screen.queryByText('Mention b')).not.toBeInTheDocument()
  expect(screen.getByText('Mention a')).toBeVisible()
  fireEvent.keyDown(window, { key: 'z' })
  await waitFor(() => expect(screen.getByText('Mention b')).toBeVisible())
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: /Undo/ })).not.toBeInTheDocument(),
  )
})

it('marks the selected mention read on the server and undoes that same change', async () => {
  const requests: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    requests.push([request.method, new URL(request.url).pathname, await request.json()])
    return new Response(null, { status: 204 })
  })
  await show([mention('a')])
  fireEvent.keyDown(window, { key: 'e' })
  const undo = await screen.findByRole('button', { name: /Undo/ })
  fireEvent.click(undo)
  await waitFor(() =>
    expect(requests).toEqual([
      ['PATCH', '/api/v1/notifications/a', { read: true }],
      ['PATCH', '/api/v1/notifications/a', { read: false }],
    ]),
  )
})
