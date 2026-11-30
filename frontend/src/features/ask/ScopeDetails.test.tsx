import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { settingsKeys } from '@/features/settings/api'
import i18n from '@/i18n'
import { ScopeDetails } from './ScopeDetails'

it('names the model to admins only, even when the models of a demoted admin are cached', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' }, workspaces: [] })
  client.setQueryData(settingsKeys.models('w2'), [
    { slot: 'chat', model: 'gpt-secret', tools: true, configured: true },
  ])
  const details = (role: string) => (
    <QueryClientProvider client={client}>
      <ScopeDetails
        scope={{
          kind: 'workspace',
          workspace: { id: 'w2', slug: 'south', name: 'South', kind: 'company', role } as Workspace,
        }}
        learned={{}}
        agentEnabled
      />
    </QueryClientProvider>
  )
  const { rerender } = render(details('admin'))
  expect(screen.getByText('Model: gpt-secret')).toBeInTheDocument()
  expect(screen.getByText('Agent available')).toBeInTheDocument()

  rerender(details('editor'))
  expect(screen.queryByText(/gpt-secret/)).toBeNull()
  expect(screen.getByText('Agent where the chat model accepts tools')).toBeInTheDocument()
})
