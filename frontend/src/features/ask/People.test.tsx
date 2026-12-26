import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { withPeople } from './api'
import type { AskPerson, AskTurn, ConversationDetail } from './api'
import { People } from './People'

vi.mock('./sourceLinks', async (original) => ({
  ...(await original<typeof import('./sourceLinks')>()),
  useSourceTargets: () => ({
    target: ({ page_id, item_id }: { page_id: string | null; item_id: string }) =>
      page_id
        ? { kind: 'link', href: `/w/acme/p/x/${page_id}` }
        : { kind: 'panel', itemId: item_id },
  }),
}))
vi.mock('@/components/ui/Avatar', () => ({ Avatar: () => null }))

const reason = (did: AskPerson['reasons'][number]['did'], title: string, page: string | null) => ({
  did,
  title,
  item_id: `item-${title}`,
  page_id: page,
  whiteboard_id: null,
  workspace_id: 'w1',
  project_id: 'p1',
  level_rank: 0,
})
const paola: AskPerson = {
  user_id: 'u1',
  name: 'Paola Neri',
  avatar_url: null,
  ask_about: 'dogane',
  reasons: [reason('decided', 'Listino 2026', 'page'), reason('wrote', 'Fornitori', null)],
}

const again = vi.fn()
const open = vi.fn()
function show(people: AskPerson[] | null) {
  const turn = { question: 'Chi sa di dogane?', outcome: 'people', people } as AskTurn
  return render(
    <MemoryRouter>
      <People turn={turn} onAskAgain={again} onOpen={open} />
    </MemoryRouter>,
  )
}

beforeEach(async () => {
  vi.clearAllMocks()
  await i18n.changeLanguage('it')
})

it('says why each person, and opens what they did', () => {
  show([paola])
  const [person] = screen.getAllByRole('listitem')
  expect(person).toHaveTextContent('Paola Neri')
  expect(person).toHaveTextContent('Chiedetemi di dogane')
  expect(person).toHaveTextContent('ha deciso Listino 2026, ha scritto Fornitori')
  expect(screen.getByRole('link', { name: 'Listino 2026' })).toHaveAttribute(
    'href',
    '/w/acme/p/x/page',
  )
  fireEvent.click(screen.getByRole('button', { name: 'Fornitori' }))
  expect(open).toHaveBeenCalledWith(expect.objectContaining({ item_id: 'item-Fornitori' }))
})

it('says the same sentence whenever there is nobody', () => {
  show([])
  expect(screen.getByText('Non ho trovato nessuno in ciò che puoi leggere')).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
})

it('keeps no names in a saved question, and searches again when asked', () => {
  show(null)
  expect(screen.getByText('I nomi non vengono salvati')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Cerca di nuovo' }))
  expect(again).toHaveBeenCalledWith('Chi sa di dogane?')
})

it('keeps the names on the screen that asked when the conversation is read again', () => {
  const read = (people: AskPerson[] | null) =>
    ({ turns: [{ id: 't1', outcome: 'people', people }] }) as unknown as ConversationDetail
  expect(withPeople(read(null), read([paola])).turns[0]!.people).toEqual([paola])
  expect(withPeople(read(null), undefined).turns[0]!.people).toBeNull()
})
