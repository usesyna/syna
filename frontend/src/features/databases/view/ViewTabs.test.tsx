import { createEvent, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { View } from '../model/types'
import { ViewTabs } from './ViewTabs'

const date = '2026-11-21T10:00:00Z'
const views = ['one', 'two', 'three'].map((id, position): View => ({
  id,
  database_id: 'db',
  name: `View ${id}`,
  layout: 'table',
  position,
  filter_revision: 0,
  has_missing_properties: false,
  page_id: null,
  config: {},
  created_at: date,
  updated_at: date,
}))

function setup() {
  const moveView = vi.fn()
  const context = {
    database: { id: 'db', views, properties: [], templates: [] },
    canEdit: true,
    actions: { moveView },
  } as unknown as DatabaseContextValue
  render(
    <DatabaseContext.Provider value={context}>
      <ViewTabs view={views[0]!} onSelect={vi.fn()} />
    </DatabaseContext.Provider>,
  )
  return { moveView }
}

const tab = (name: string) => screen.getByRole('tab', { name: `View ${name}` })
const box = { left: 0, width: 100 } as DOMRect
const transfer = () => ({ dataTransfer: { setData: vi.fn() } })
const over = (target: Element, clientX: number) => {
  const wrapper = target.parentElement!
  vi.spyOn(wrapper, 'getBoundingClientRect').mockReturnValue(box)
  const event = createEvent.dragOver(wrapper)
  Object.defineProperty(event, 'clientX', { value: clientX })
  fireEvent(wrapper, event)
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it.each([
  ['one', 'three', 30, 'three'],
  ['one', 'three', 80, null],
  ['three', 'one', 30, 'one'],
  ['three', 'two', 30, 'two'],
  ['two', 'one', 30, 'one'],
])('drops %s on %s at x=%i before %s', (from, to, x, before) => {
  const { moveView } = setup()
  fireEvent.dragStart(tab(from).parentElement!, transfer())
  over(tab(to), x)
  fireEvent.drop(tab(to).parentElement!)
  expect(moveView).toHaveBeenCalledWith(from, before)
})

it('drags the active tab, which also holds the menu', () => {
  const { moveView } = setup()
  expect(tab('one').parentElement).toHaveAttribute('draggable', 'true')
  fireEvent.dragStart(tab('one').parentElement!, transfer())
  over(tab('two'), 80)
  fireEvent.drop(tab('two').parentElement!)
  expect(moveView).toHaveBeenCalledWith('one', 'three')
})

it('drops in the empty room after the tabs at the end', () => {
  const { moveView } = setup()
  fireEvent.dragStart(tab('one').parentElement!, transfer())
  const row = screen.getByRole('tablist').parentElement!
  fireEvent.dragOver(row)
  fireEvent.drop(row)
  expect(moveView).toHaveBeenCalledWith('one', null)
})

it('does nothing when dropped where it already is', () => {
  const { moveView } = setup()
  fireEvent.dragStart(tab('two').parentElement!, transfer())
  over(tab('three'), 30)
  fireEvent.drop(tab('three').parentElement!)
  fireEvent.dragStart(tab('two').parentElement!, transfer())
  over(tab('two'), 30)
  fireEvent.drop(tab('two').parentElement!)
  expect(moveView).not.toHaveBeenCalled()
})

it('opens the menu of the active tab on click', async () => {
  setup()
  await userEvent.setup().click(tab('one'))
  expect(screen.getByRole('menuitem', { name: 'Rename' })).toBeVisible()
})
