import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { PageEditor } from './editors'

const linkablePages = vi.hoisted(() =>
  vi.fn(async () => [
    { id: 'handbook', title: 'Handbook', icon: '📘' },
    { id: 'plan', title: 'Plan', icon: null },
  ]),
)

vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  linkablePages,
}))

vi.mock('../context', () => ({
  useDatabaseContext: () => ({ database: { id: 'db' } }),
}))

const docs: Property = { id: 'docs', name: 'Docs', type: 'page', config: {}, deleted_at: null }

it('links pages of the project and unlinks the ones already linked', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const change = vi.fn()
  const linked = [{ id: 'plan', title: 'Plan', icon: null }]
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PageEditor prop={docs} value={linked} onChange={change} onClose={vi.fn()} />
    </QueryClientProvider>,
  )

  const handbook = await screen.findByRole('option', { name: /Handbook/ })
  expect(linkablePages).toHaveBeenCalledWith('db', '', expect.anything())
  // A page already linked is offered for removal, not again for adding.
  expect(screen.getAllByRole('option', { name: /Plan/ })).toHaveLength(1)
  await user.click(handbook)
  expect(change).toHaveBeenLastCalledWith([
    ...linked,
    { id: 'handbook', title: 'Handbook', icon: '📘' },
  ])
  await user.click(screen.getByRole('option', { name: /Plan/ }))
  expect(change).toHaveBeenLastCalledWith([])
})
