import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ClaudeApproval } from './ClaudeApproval'
import { ClaudeInstall } from './ClaudeInstall'

afterEach(() => vi.unstubAllGlobals())

it('refreshes the command for the selected hooks and shows individual file destinations', async () => {
  await i18n.changeLanguage('en')
  const fetch = vi.fn(async (request: string | Request) => {
    if (typeof request === 'string') {
      return new Response(null, { status: 302, headers: { Location: 'http://syna.test/token' } })
    }
    const options = await request.clone().json()
    const selection = options.hooks.join('-')
    return Response.json({
      url: options.issue_link ? `https://syna.test/install/${selection}` : null,
      expires_at: new Date(Date.now() + 900_000).toISOString(),
      files: [
        {
          name: 'settings.hooks.json',
          kind: 'settings',
          destination: '.claude/settings.local.json',
          preview: options.hooks.includes('save') ? 'SessionStart, SessionEnd' : 'SessionStart',
        },
        { name: 'token', kind: 'token', destination: '~/.claude/syna/test/token' },
      ],
    })
  })
  vi.stubGlobal('fetch', fetch)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const settings = { project_id: 'project', scope: 'repository', level_rank: 10 } as const
  const { rerender } = render(
    <QueryClientProvider client={queryClient}>
      <ClaudeInstall
        options={{ ...settings, hooks: ['context', 'save'] }}
        tokenSummary="Read and write"
      />
    </QueryClientProvider>,
  )
  expect(await screen.findByLabelText('Terminal, in the repository')).toHaveTextContent(
    /curl -q -fsS --proto '=https'.*'https:\/\/syna\.test\/install\/context-save\/bootstrap'.*200.*sh/,
  )
  rerender(
    <QueryClientProvider client={queryClient}>
      <ClaudeInstall options={{ ...settings, hooks: ['context'] }} tokenSummary="Read only" />
    </QueryClientProvider>,
  )
  expect(screen.queryByText(/install\/context-save/)).toBeNull()
  await waitFor(() =>
    expect(screen.getByLabelText('Terminal, in the repository')).toHaveTextContent(
      "'https://syna.test/install/context/bootstrap'",
    ),
  )
  expect(screen.getByText('Read only')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Download the files' }))
  expect(screen.getByText('~/.claude/syna/test/token')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Download token' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Download token' }))
  expect(await screen.findByText(/Download failed/)).toBeVisible()
  expect(fetch).toHaveBeenCalledWith(
    '/install/context?file=token',
    expect.objectContaining({ credentials: 'same-origin', redirect: 'error' }),
  )
  expect(screen.getByText('SessionStart')).toBeInTheDocument()
  expect(screen.queryByText(/SessionEnd/)).toBeNull()
  queryClient.clear()
})

it.each(['token', 'zip'])('can replace a previous token after downloading %s', async (file) => {
  await i18n.changeLanguage('en')
  const previous = '11111111-1111-4111-8111-111111111111'
  const current = '22222222-2222-4222-8222-222222222222'
  const revoked = vi.fn()
  const fetch = vi.fn(async (request: string | Request) => {
    if (typeof request === 'string') return new Response('download content')
    if (request.method === 'DELETE') {
      revoked(new URL(request.url).pathname)
      return new Response(null, { status: 204 })
    }
    const options = await request.json()
    return Response.json({
      binding_id: options.issue_link ? current : null,
      url: options.issue_link ? 'http://127.0.0.1:8010/install/new' : null,
      expires_at: new Date(Date.now() + 900_000).toISOString(),
      files: [{ name: 'token', kind: 'token', destination: `~/.claude/syna/${current}/token` }],
    })
  })
  vi.stubGlobal('fetch', fetch)
  const clickDownload = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    render(
      <QueryClientProvider client={queryClient}>
        <ClaudeInstall
          options={{
            project_id: 'project',
            scope: 'repository',
            level_rank: 10,
            hooks: ['context'],
          }}
        />
      </QueryClientProvider>,
    )
    expect(await screen.findByLabelText('Terminal, in the repository')).toHaveTextContent(
      "curl -q -fsS --proto '=http' --noproxy '*'",
    )
    fireEvent.click(screen.getByRole('button', { name: 'Download the files' }))
    fireEvent.click(
      screen.getByRole('button', {
        name: file === 'zip' ? 'Download all as ZIP' : 'Download token',
      }),
    )
    await waitFor(() => expect(clickDownload).toHaveBeenCalledOnce())
    expect(fetch).toHaveBeenCalledWith(`/install/new?file=${file}`, expect.anything())

    expect(screen.getByText(/After saving both configuration files/)).toBeVisible()
    const input = screen.getByLabelText('Previous installation ID')
    const button = screen.getByRole('button', { name: 'Revoke previous token' })
    expect(button).toBeDisabled()
    fireEvent.change(input, { target: { value: current } })
    expect(button).toBeDisabled()
    expect(revoked).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: previous } })
    fireEvent.click(button)
    expect(await screen.findByRole('status')).toHaveTextContent('Previous token revoked')
    expect(revoked).toHaveBeenCalledExactlyOnceWith(`/api/v1/mcp/claude-code/bindings/${previous}`)
  } finally {
    clickDownload.mockRestore()
    queryClient.clear()
  }
})

it('shows the terminal code and submits approval only after an explicit click', async () => {
  await i18n.changeLanguage('en')
  const fetch = vi.fn<(request: Request) => Promise<Response>>()
  fetch.mockResolvedValue(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetch)
  const queryClient = new QueryClient()
  const grant = 'a'.repeat(43)
  const challenge = '0123456789abcdef'.repeat(4)
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ClaudeApproval request={`${grant}.${challenge}`} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(screen.getByText('0123456789AB')).toBeVisible()
  expect(fetch).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Approve installation' }))
  expect(await screen.findByRole('status')).toHaveTextContent(/approved/i)
  const [request] = fetch.mock.calls[0]!
  expect(request.url).toContain(`/api/v1/mcp/claude-code/install/${grant}/approve`)
  expect(request.method).toBe('POST')
  expect(request.redirect).toBe('error')
  expect(await request.json()).toEqual({ challenge })
  queryClient.clear()
})
