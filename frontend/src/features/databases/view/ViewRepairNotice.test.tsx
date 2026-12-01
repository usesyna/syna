import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ViewRepairNotice } from './ViewRepairNotice'

const { state, updateView } = vi.hoisted(() => ({
  state: { canEdit: true, hasMissingProperties: true },
  updateView: vi.fn(),
}))

vi.mock('../context', () => ({
  useDatabaseContext: () => ({ canEdit: state.canEdit, actions: { updateView } }),
  useCanEditView: () => state.canEdit,
}))

vi.mock('../viewContext', () => ({
  useViewControls: () => ({
    view: { id: 'board', has_missing_properties: state.hasMissingProperties },
  }),
}))

describe('view repair notice', () => {
  beforeEach(() => {
    state.canEdit = true
    state.hasMissingProperties = true
    updateView.mockReset()
  })

  it('warns readers about missing properties and reserves repair for editors', () => {
    state.canEdit = false
    render(<ViewRepairNotice />)
    expect(screen.getByRole('status')).toHaveTextContent('properties that are no longer available')
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('repairs the current view once and clears the warning on success', async () => {
    let complete!: () => void
    updateView.mockImplementation(
      () =>
        new Promise((resolve) => {
          complete = () => {
            state.hasMissingProperties = false
            resolve({ has_missing_properties: false })
          }
        }),
    )
    render(<ViewRepairNotice />)
    const button = screen.getByRole('button', { name: 'Remove missing references' })
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-busy', 'true')
    fireEvent.click(button)
    expect(updateView).toHaveBeenCalledExactlyOnceWith('board', {
      repair_missing_properties: true,
    })
    complete()
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  })

  it('keeps repair available after a failed request', async () => {
    updateView.mockResolvedValue(null)
    render(<ViewRepairNotice />)
    const button = screen.getByRole('button', { name: 'Remove missing references' })
    fireEvent.click(button)
    await waitFor(() => expect(button).not.toHaveAttribute('aria-busy'))
    expect(screen.getByRole('status')).toBeVisible()
  })
})
