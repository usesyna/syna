import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { toLocalInput } from '@/features/account/status/time'
import { setMessageReminder } from '../api'
import { ReminderDialog } from './ReminderDialog'

vi.mock('../api', () => ({ setMessageReminder: vi.fn() }))

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('requires a future time and schedules a reminder for the exact selected reply', async () => {
  const onSaved = vi.fn()
  const onClose = vi.fn()
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <ReminderDialog
          messageId="reply-id"
          onClose={onClose}
          onSaved={onSaved}
          restoreFocus={vi.fn()}
        />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const time = screen.getByLabelText('Remind me at')
  const save = screen.getByRole('button', { name: 'Set reminder' })
  fireEvent.change(time, { target: { value: '2000-01-01T09:00' } })
  await user.click(save)
  expect(screen.getByText('Choose a time in the future.')).toBeInTheDocument()
  expect(setMessageReminder).not.toHaveBeenCalled()

  const value = toLocalInput(new Date(Date.now() + 120 * 60_000))
  const at = new Date(value)
  vi.mocked(setMessageReminder).mockRejectedValueOnce(
    new ApiError(422, { code: 'message_reminder.past' }),
  )
  vi.mocked(setMessageReminder).mockResolvedValueOnce({ due_at: at.toISOString() })
  fireEvent.change(time, { target: { value } })
  await user.click(save)
  expect(await screen.findByText('Choose a time in the future.')).toBeInTheDocument()
  expect(onClose).not.toHaveBeenCalled()

  await user.click(save)
  expect(setMessageReminder).toHaveBeenLastCalledWith('reply-id', at)
  expect(onClose).toHaveBeenCalledOnce()
  expect(onSaved).toHaveBeenCalledWith(expect.stringMatching(/^Reminder set for /))
})
