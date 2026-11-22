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
  vi.unstubAllEnvs()
  vi.useRealTimers()
})

it.each([
  ['spring gap', '2026-03-29T00:30:00Z', '2026-03-29T02:30', '03:30 GMT+2', '2026-03-29T01:30:00Z'],
  [
    'first occurrence',
    '2026-10-25T00:10:00Z',
    '2026-10-25T02:30',
    '02:30 GMT+2',
    '2026-10-25T00:30:00Z',
  ],
  [
    'second occurrence',
    '2026-10-25T01:10:00Z',
    '2026-10-25T02:30',
    '02:30 GMT+1',
    '2026-10-25T01:30:00Z',
  ],
])(
  'shows and submits the resolved browser time for the %s',
  async (_edge, now, value, preview, dueAt) => {
    vi.stubEnv('TZ', 'Europe/Rome')
    vi.setSystemTime(new Date(now))
    vi.mocked(setMessageReminder).mockResolvedValue({ due_at: dueAt })
    const onClose = vi.fn()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <ReminderDialog
            messageId="reply-id"
            onClose={onClose}
            onSaved={vi.fn()}
            restoreFocus={vi.fn()}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    )

    fireEvent.change(screen.getByLabelText('Remind me at'), { target: { value } })
    expect(screen.getByRole('status')).toHaveTextContent(`Will remind you at ${preview}.`)
    expect(setMessageReminder).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Set reminder' }))
    expect(setMessageReminder).toHaveBeenCalledWith('reply-id', new Date(dueAt))
    expect(onClose).toHaveBeenCalledOnce()
  },
)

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
