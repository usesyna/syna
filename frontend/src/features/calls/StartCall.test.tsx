import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Conversation } from '@/features/conversations/api'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { StartCallButton } from './StartCall'

const workspace = {
  id: 'acme',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'editor',
  clearance_rank: 10,
  calls: 'google_meet',
  call_room_host: null,
} as unknown as Workspace

const conversation = { id: 'launch', archived_at: null } as unknown as Conversation

/** Starting a call is refused with `code`. */
function mount(code: string) {
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/instance')) {
      return Response.json({ capabilities: ['google_sign_in'], services: {} })
    }
    if (request.method === 'POST' && url.pathname.endsWith('/calls')) {
      return Response.json({ detail: 'Refused', code, params: {} }, { status: 409 })
    }
    return Response.json({})
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/acme/c/launch']}>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <TooltipProvider>
            <Toaster>
              <StartCallButton conversation={conversation} />
            </Toaster>
          </TooltipProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('starting a Google Meet call', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })
  afterEach(() => vi.unstubAllGlobals())

  it('without a Google account, offers to connect one or to use a link of their own', async () => {
    mount('call.google_required')
    fireEvent.click(screen.getByRole('button', { name: 'Start a call' }))
    expect(await screen.findByRole('button', { name: 'Connect Google' })).toBeVisible()
    expect(screen.getByLabelText('Your meeting link')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Save and start call' })).toBeVisible()
  })

  it('when Google refuses the connection, offers only to connect it again', async () => {
    mount('call.google_reconnect')
    fireEvent.click(screen.getByRole('button', { name: 'Start a call' }))
    expect(await screen.findByRole('button', { name: 'Connect again' })).toBeVisible()
    // A link of their own would not be used: the call goes to Google first.
    expect(screen.queryByLabelText('Your meeting link')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save and start call' })).toBeNull()
  })
})
