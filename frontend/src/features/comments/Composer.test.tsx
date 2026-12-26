import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { Composer } from './Composer'

vi.mock('./CommentsContext', () => ({
  useComments: () => ({
    workspace: { id: 'workspace' },
    page: { id: 'page' },
    startWriting: () => {},
    mentionable: [
      { id: 'first', name: 'Andrea Rossi', email: 'first@example.com', canRead: true },
      { id: 'second', name: 'Andrea Rossi', email: 'second@example.com', canRead: true },
      {
        id: 'invitation',
        name: 'luca@partner.example',
        email: '',
        canRead: true,
        invited: {
          id: 'invitation',
          state: 'pending',
          email: 'luca@partner.example',
          user_id: null,
        },
      },
    ],
  }),
}))

it('submits the comment mention selected by email from two people with the same name', () => {
  const submit = vi.fn().mockResolvedValue(undefined)
  render(
    <TooltipProvider>
      <Composer label="Comment" placeholder="Comment" submitLabel="Send" onSubmit={submit} />
    </TooltipProvider>,
  )
  const input = screen.getByRole('textbox', { name: 'Comment' })
  const trigger = document.createTextNode('@')
  input.append(trigger)
  window.getSelection()!.collapse(trigger, 1)
  fireEvent.input(input)
  expect(screen.getAllByRole('option', { name: /Andrea Rossi/ })).toHaveLength(2)
  const second = screen.getByRole('option', { name: /second@example.com/ })
  expect(second).toBeVisible()
  fireEvent.click(second)
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(submit).toHaveBeenCalledWith([{ type: 'userMention', attrs: { userId: 'second' } }])
})

it('offers who is invited with their state and keeps the id of the invitation', () => {
  const submit = vi.fn().mockResolvedValue(undefined)
  render(
    <TooltipProvider>
      <Composer label="Comment" placeholder="Comment" submitLabel="Send" onSubmit={submit} />
    </TooltipProvider>,
  )
  const input = screen.getByRole('textbox', { name: 'Comment' })
  const trigger = document.createTextNode('@luca')
  input.append(trigger)
  window.getSelection()!.collapse(trigger, 5)
  fireEvent.input(input)
  const option = screen.getByRole('option', { name: /luca@partner.example/ })
  expect(option).toHaveTextContent('Pending')
  fireEvent.click(option)
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(submit).toHaveBeenCalledWith([{ type: 'userMention', attrs: { userId: 'invitation' } }])
})
