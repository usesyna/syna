import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import * as api from './api'
import type { ConversationDetail } from './api'
import { AskPage } from './AskPage'
import * as stream from './stream'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('keeps a new question separate when a stopped first reply finishes saving', async () => {
  await i18n.changeLanguage('en')
  const workspace = {
    id: 'w1',
    slug: 'north',
    name: 'North',
    kind: 'company',
    role: 'viewer',
  } as Workspace
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [workspace] })
  client.setQueryData(queryKeys.instance, {})
  client.setQueryData(queryKeys.projects(workspace.id), [])
  client.setQueryData(api.askKeys.preferences, { log_questions: false })
  vi.stubGlobal('fetch', async () => Response.json({ show_intro: false }))
  let finishSave!: (detail: ConversationDetail) => void
  const saved = new Promise<ConversationDetail>((resolve) => {
    finishSave = resolve
  })
  const recovery = vi.spyOn(api, 'getConversation').mockReturnValue(saved)
  const ask = vi.spyOn(stream, 'askStream').mockImplementation((_request, handlers, signal) => {
    handlers.onStart({ query: 'release', sources: [], conversation_id: 'c1', turn_id: 't1' })
    return new Promise((_resolve, reject) =>
      signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
    )
  })
  const firstQuestion = 'What blocks the release?'
  const router = createMemoryRouter([{ path: '/w/:workspace/ask/*', element: <AskPage /> }], {
    initialEntries: ['/w/north/ask'],
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ShellPageContext.Provider
          value={{
            workspace,
            setTitle: () => {},
            topBarSlots: { actions: document.body, level: null, presence: null },
          }}
        >
          <RouterProvider router={router} />
        </ShellPageContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )

  const composer = screen.getByRole('textbox', { name: 'Your question' })
  fireEvent.change(composer, { target: { value: firstQuestion } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  fireEvent.click(screen.getByRole('button', { name: 'Stop the answer' }))
  await waitFor(() => expect(recovery).toHaveBeenCalledOnce())

  fireEvent.click(screen.getByRole('button', { name: 'New question' }))
  const createdAt = '2026-11-22T10:00:00Z'
  await act(async () => {
    finishSave({
      id: 'c1',
      title: firstQuestion,
      workspace_id: workspace.id,
      project_id: null,
      created_at: createdAt,
      updated_at: createdAt,
      turns: [
        {
          id: 't1',
          conversation_id: 'c1',
          question: firstQuestion,
          created_at: createdAt,
          mode: 'answer',
          outcome: 'answered',
          stopped: true,
          answer: 'The release is blocked.',
          ceiling_limited: false,
          conversation_title: firstQuestion,
          feedback: null,
          logged_unanswered: false,
          model: null,
          model_level_rank: null,
          model_workspace_id: null,
          notice: null,
          proposals: [],
          query: 'release',
          retryable: false,
          sources: [],
          sources_unavailable: false,
          steps: [],
          withheld: false,
          workspaces_left_out: false,
        },
      ],
    })
  })

  expect(router.state.location.pathname).toBe('/w/north/ask')
  const nextQuestion = 'Who owns the rollout?'
  fireEvent.change(composer, { target: { value: nextQuestion } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  const nextRequest = ask.mock.calls[1]?.[0]
  expect(nextRequest).toMatchObject({ question: nextQuestion, workspace_id: workspace.id })
  expect(nextRequest).not.toHaveProperty('conversation_id')
})
