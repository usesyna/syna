import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import type * as Api from '../api'
import { MoreMenu, ShapeMenu } from './BlockMenus'
import { setBlockUi, useBlockDialog, useBlockUi } from './uiState'

const { mutate, notify } = vi.hoisted(() => ({ mutate: vi.fn(), notify: vi.fn() }))

vi.mock('../api', async (original) => ({
  ...(await original<typeof Api>()),
  useSetBlockShape: () => ({ mutate, isPending: false, variables: undefined }),
}))
vi.mock('@/lib/toast', () => ({ useToast: () => notify }))

function Refreshing() {
  const [ui] = useBlockUi('rule')
  return <output>{ui.refresh ? 'refreshing' : 'still'}</output>
}

function Dialog() {
  return <output>{useBlockDialog()?.kind ?? 'none'}</output>
}

function shapeMenu(runs = true) {
  render(
    <>
      <ShapeMenu ruleId="rule" shape="auto" updatedAt="2027-01-04T08:00:00Z" runs={runs} />
      <Refreshing />
    </>,
  )
}

beforeEach(() => {
  mutate.mockReset()
  notify.mockReset()
  setBlockUi('rule', { menu: null, refresh: null })
})

describe('the shape of a living block', () => {
  it('lists every shape, says which one is on, and writes again in the one chosen', async () => {
    const user = userEvent.setup()
    shapeMenu()
    await user.click(screen.getByRole('button', { name: 'Shape: Automatic' }))
    expect(screen.getAllByRole('menuitemradio').map((item) => item.textContent)).toEqual([
      'Automatic',
      'List',
      'Headings',
      'Callouts',
      'Table',
      'To-dos',
      'Columns',
      'Numbers',
    ])
    expect(screen.getByRole('menuitemradio', { name: 'Automatic' })).toBeChecked()

    await user.click(screen.getByRole('menuitemradio', { name: 'Table' }))
    expect(mutate).toHaveBeenCalledWith(
      { ruleId: 'rule', shape: 'table', run: true },
      expect.any(Object),
    )
    expect(screen.getByRole('status')).toHaveTextContent('refreshing')
  })

  it('leaves the block alone when its own shape is chosen again', async () => {
    const user = userEvent.setup()
    shapeMenu()
    await user.click(screen.getByRole('button', { name: 'Shape: Automatic' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Automatic' }))
    expect(mutate).not.toHaveBeenCalled()
  })

  it('keeps the choice of a block whose rule is stopped, without a refresh', async () => {
    const user = userEvent.setup()
    shapeMenu(false)
    await user.click(screen.getByRole('button', { name: 'Shape: Automatic' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Columns' }))
    expect(mutate).toHaveBeenCalledWith(
      { ruleId: 'rule', shape: 'columns', run: false },
      expect.any(Object),
    )
    expect(screen.getByRole('status')).toHaveTextContent('still')
  })

  it('says so when the shape could not be changed, and stops waiting', async () => {
    mutate.mockImplementation((_: unknown, options: { onError: (error: Error) => void }) =>
      options.onError(new Error('no')),
    )
    const user = userEvent.setup()
    shapeMenu()
    await user.click(screen.getByRole('button', { name: 'Shape: Automatic' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Numbers' }))
    expect(notify).toHaveBeenCalledWith(
      expect.objectContaining({ tone: 'error', title: "The shape couldn't be changed" }),
    )
    expect(screen.getByRole('status')).toHaveTextContent('still')
  })
})

describe('the rest of what is done to a block', () => {
  function moreMenu(editable: boolean) {
    render(
      <MemoryRouter>
        <MoreMenu ruleId="rule" editable={editable} ruleHref="/rule" />
        <Dialog />
      </MemoryRouter>,
    )
  }

  it('opens the dialog that turns it into ordinary text', async () => {
    const user = userEvent.setup()
    moreMenu(true)
    await user.click(screen.getByRole('button', { name: 'More for this block' }))
    expect(screen.getByRole('menuitem', { name: 'Edit what it answers' })).toBeVisible()
    await user.click(screen.getByRole('menuitem', { name: 'Turn into ordinary text' }))
    expect(await screen.findByText('detach')).toBeInTheDocument()
  })

  it('offers no question to edit on a digest', async () => {
    const user = userEvent.setup()
    moreMenu(false)
    await user.click(screen.getByRole('button', { name: 'More for this block' }))
    expect(screen.queryByRole('menuitem', { name: 'Edit what it answers' })).toBeNull()
    expect(screen.getByRole('menuitem', { name: 'Open the rule' })).toBeVisible()
  })
})
