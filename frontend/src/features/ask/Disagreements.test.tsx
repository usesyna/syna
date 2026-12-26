import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import type { AskDisagreement, AskSource } from './api'
import { Disagreements } from './Disagreements'

const acme = { id: 'w1', slug: 'acme' } as Workspace

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useWorkspaces: () => [acme, { id: 'w2', slug: 'other' }],
}))
vi.mock('@/features/shell/WorkspaceContext', async (original) => ({
  ...(await original<typeof import('@/features/shell/WorkspaceContext')>()),
  useCurrentWorkspace: () => acme,
}))
vi.mock('@/features/memories/api', async (original) => ({
  ...(await original<typeof import('@/features/memories/api')>()),
  usePeopleNames: () => new Map([['u1', 'Paola Neri']]),
}))
vi.mock('./sourceLinks', async (original) => ({
  ...(await original<typeof import('./sourceLinks')>()),
  useSourceTargets: () => ({ target: () => ({ kind: 'panel', itemId: 'item' }) }),
}))

function source(number: number, title: string, dated: string | null): AskSource {
  return {
    state: 'available',
    number,
    title,
    workspace_id: 'w2',
    dated_at: dated,
    occurred_at: null,
  } as AskSource
}

const sources = new Map([
  [1, source(1, 'Mail from Alfa', '2026-03-05T09:00:00Z')],
  [2, source(2, 'Contract', null)],
])

const open: AskDisagreement = {
  sides: [
    {
      number: 2,
      quote: 'The penalty is 5 percent.',
      author: { name: 'P. Neri', user_id: 'u1', external_id: null },
      holds_when: null,
    },
    { number: 1, quote: 'The penalty is 3 percent.', author: null, holds_when: null },
  ],
  contradiction_id: 'c1',
  decided: false,
  resolution: null,
  winner: null,
  effective_on: null,
  can_decide: true,
}

it('says that a source changed after the answer, next to the date of the words shown', () => {
  const changed = new Map(sources)
  changed.set(1, { ...sources.get(1)!, changed_since: true })
  changed.set(2, { ...sources.get(2)!, changed_since: true })
  show(open, changed)
  const [contract, mail] = within(screen.getByRole('list')).getAllByRole('listitem')
  expect(contract).toHaveTextContent('changed after this answer')
  expect(contract).not.toHaveTextContent('date not known')
  expect(mail).toHaveTextContent(/2026, changed after this answer/)
})

function show(entry: AskDisagreement, known = sources) {
  const onOpen = vi.fn()
  render(
    <MemoryRouter>
      <Disagreements disagreements={[entry]} sources={known} onOpen={onOpen} />
    </MemoryRouter>,
  )
  return onOpen
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('shows what each source says, when and by whom, and where to decide', () => {
  const onOpen = show(open)
  const box = screen.getByRole('region', { name: 'Two sources say different things' })
  const [older, newer] = within(box).getAllByRole('listitem')
  expect(older).toHaveTextContent('The penalty is 5 percent.')
  expect(older).toHaveTextContent('date not known')
  expect(older).toHaveTextContent('Paola Neri')
  expect(newer).toHaveTextContent('The penalty is 3 percent.')
  expect(newer).toHaveTextContent('2026')

  fireEvent.click(within(newer!).getByRole('button', { name: 'Mail from Alfa' }))
  expect(onOpen).toHaveBeenCalledWith(sources.get(1))
  // In the workspace of the sources, which may not be the one in the address.
  expect(screen.getByRole('link', { name: 'Decide which one is right' })).toHaveAttribute(
    'href',
    '/w/other/review/contradictions?case=c1',
  )
})

it('offers no decision to who cannot take it, and says who can', () => {
  show({ ...open, can_decide: false })
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
  expect(screen.getByText(/Whoever can edit both sources can/)).toBeVisible()
})

it('says what was decided since, with the way to it', async () => {
  show({
    ...open,
    decided: true,
    resolution: 'supersede',
    winner: 1,
    effective_on: '2026-03-01',
  })
  expect(screen.getByText(/source 1 applies from/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'See the decision' })).toHaveAttribute(
    'href',
    '/w/other/review/contradictions?view=decisions&case=c1',
  )
})

it('tells a real difference of cases from no conflict at all', () => {
  show({ ...open, decided: true, resolution: 'both' })
  expect(screen.getByText(/they don’t contradict each other/)).toBeVisible()
})

it('shows nothing when a source is not there to be read', () => {
  show(open, new Map([[1, sources.get(1)!]]))
  expect(screen.queryByRole('region')).not.toBeInTheDocument()
})
