import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import '@/i18n'
import { LivingBlockDialog } from './LivingBlockDialog'

const { mutate } = vi.hoisted(() => ({ mutate: vi.fn() }))

vi.mock('../api', () => ({ useCreateLivingBlock: () => ({ mutate }) }))
vi.mock('../PartEditors', () => ({ ProjectScope: () => null }))

it.each([
  {
    choice: 'Every morning',
    help: "At 07:00 in the workspace's time zone, and whenever you refresh it.",
    trigger: {
      type: 'schedule',
      every: 'daily',
      time: '07:00',
      weekday: null,
      interval_minutes: null,
    },
  },
  {
    choice: 'Only when asked',
    help: 'Only when someone refreshes it.',
    trigger: { type: 'manual' },
  },
  {
    choice: 'When sources change',
    help: 'A few minutes after something changes in memory, and whenever you refresh it.',
    trigger: { type: 'memory_item', events: ['created', 'updated'], debounce_seconds: 300 },
  },
])('shows and submits the $choice refresh option', async ({ choice, help, trigger }) => {
  mutate.mockClear()
  const user = userEvent.setup()
  render(
    <LivingBlockDialog
      open
      onOpenChange={vi.fn()}
      pageId="page"
      workspace={{ id: 'workspace' } as Workspace}
      onCreated={vi.fn()}
    />,
  )

  expect(screen.getByRole('radio', { name: 'Every morning' })).toBeChecked()
  if (choice !== 'Every morning') await user.click(screen.getByRole('radio', { name: choice }))
  expect(screen.getByText(help)).toBeVisible()
  await user.type(
    screen.getByRole('textbox', { name: 'What should it answer?' }),
    'Upcoming events',
  )
  await user.click(screen.getByRole('button', { name: 'Add block' }))

  expect(mutate).toHaveBeenCalledWith(
    { instruction: 'Upcoming events', project_ids: [], trigger },
    expect.any(Object),
  )
})
