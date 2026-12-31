import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { SourceStep } from './SourceStep'

beforeEach(() => i18n.changeLanguage('en'))

function open(workspace: Partial<Workspace>) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: { id: 'w', slug: 'lab', kind: 'company', ...workspace } as Workspace,
            allWorkspaces: false,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <SourceStep
            workspaceSlug="lab"
            project={{ id: 'p', slug: 'atlas' } as Project}
            initialSource="notion"
            parentPageId={null}
          />
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return screen.queryByRole('link', { name: /Confluence or Jira/ })
}

it('leads who runs the workspace to the import of a whole Confluence or Jira', () => {
  expect(open({ role: 'admin' })).toHaveAttribute('href', '/w/lab/atlassian-import?project=atlas')
})

it.each([{ role: 'editor' }, { role: 'owner', kind: 'personal' }] as Partial<Workspace>[])(
  'shows no way to it to who may not make one: %o',
  (workspace) => {
    expect(open(workspace)).toBeNull()
  },
)
