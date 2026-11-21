import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ClaudeInstall } from './ClaudeInstall'

afterEach(() => vi.unstubAllGlobals())

it('refreshes the command for the selected hooks and shows individual file destinations', async () => {
  await i18n.changeLanguage('en')
  const fetch = vi.fn(async (request: Request) => {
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
    "curl -fsS 'https://syna.test/install/context-save' | sh",
  )
  rerender(
    <QueryClientProvider client={queryClient}>
      <ClaudeInstall options={{ ...settings, hooks: ['context'] }} tokenSummary="Read only" />
    </QueryClientProvider>,
  )
  expect(screen.queryByText(/install\/context-save/)).toBeNull()
  await waitFor(() =>
    expect(screen.getByLabelText('Terminal, in the repository')).toHaveTextContent(
      "curl -fsS 'https://syna.test/install/context' | sh",
    ),
  )
  expect(screen.getByText('Read only')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Download the files' }))
  expect(screen.getByText('~/.claude/syna/test/token')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Download token' })).toBeEnabled()
  expect(screen.getByText('SessionStart')).toBeInTheDocument()
  expect(screen.queryByText(/SessionEnd/)).toBeNull()
  queryClient.clear()
})
