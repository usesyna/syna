import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ShellPageContext, useWorkspaceCrumb } from './WorkspaceContext'
import type { ShellPageValue } from './WorkspaceContext'

function Page({ shown }: { shown: boolean }) {
  useWorkspaceCrumb(shown)
  return null
}

it('hides the workspace crumb while a page asks, and gives it back when the page goes', () => {
  const setWorkspaceCrumb = vi.fn()
  const shell = { setWorkspaceCrumb } as unknown as ShellPageValue
  const { rerender, unmount } = render(
    <ShellPageContext.Provider value={shell}>
      <Page shown={false} />
    </ShellPageContext.Provider>,
  )
  expect(setWorkspaceCrumb).toHaveBeenLastCalledWith(false)
  rerender(
    <ShellPageContext.Provider value={shell}>
      <Page shown />
    </ShellPageContext.Provider>,
  )
  expect(setWorkspaceCrumb).toHaveBeenLastCalledWith(true)
  rerender(
    <ShellPageContext.Provider value={shell}>
      <Page shown={false} />
    </ShellPageContext.Provider>,
  )
  unmount()
  expect(setWorkspaceCrumb).toHaveBeenLastCalledWith(true)
})
