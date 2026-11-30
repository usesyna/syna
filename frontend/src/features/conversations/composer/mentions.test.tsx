import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Conversation, WorkspaceMember } from '../api'
import type { PeopleDirectory } from '../people'
import { Composer } from './Composer'

vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ role: 'guest' }),
}))
vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useProjects: () => ({ data: [] }),
}))
vi.mock('../commands/useSlashCommands', () => ({ useSlashCommands: () => ({ commands: [] }) }))
vi.mock('../scheduled/useScheduleSender', () => ({ useScheduleSender: () => ({ zone: 'UTC' }) }))
vi.mock('../scheduled/ScheduleMenu', () => ({ ScheduleMenu: () => null }))
vi.mock('../emoji/EmojiPicker', () => ({ EmojiPicker: () => null }))
vi.mock('../emoji/data', () => ({ useEmojiSections: () => ({ data: [] }) }))
vi.mock('../people', () => ({ usePeopleDirectory: () => ({ name: () => 'Andrea Rossi' }) }))

it('finds the second namesake by email and sends that account’s mention', async () => {
  // jsdom has no layout. Give the suggestion popover a visible anchor and viewport.
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 640, 480))
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(640)
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(480)
  Range.prototype.getClientRects ??= () => document.body.getClientRects()
  Range.prototype.getBoundingClientRect ??= () => document.body.getBoundingClientRect()
  const send = vi.fn()
  const user = userEvent.setup()
  const people = {
    me: 'writer',
    meName: 'Writer',
    workspaceId: 'workspace',
    workspaceSlug: 'workspace',
    loading: false,
    name: () => 'Andrea Rossi',
    person: () => undefined,
    bot: () => undefined,
    people: ['first', 'second', 'third'].map(
      (id) =>
        ({
          user_id: id,
          name: id === 'third' ? 'Alex' : 'Andrea Rossi',
          email: id === 'third' ? 'alex@example.com' : `andrea@team.${id}.example`,
          status: 'active',
        }) as WorkspaceMember,
    ),
    status: () => null,
    presence: () => 'offline',
    paused: () => null,
  } satisfies PeopleDirectory
  render(
    <TooltipProvider>
      <Composer
        conversation={{ id: 'channel', kind: 'channel' } as Conversation}
        people={people}
        channels={[]}
        placeholder="Message"
        onSend={send}
      />
    </TooltipProvider>,
  )
  await user.click(screen.getByRole('button', { name: 'Mention someone or something' }))
  expect(await screen.findAllByRole('option', { name: /Andrea Rossi/ })).toHaveLength(2)
  expect(screen.getByRole('option', { name: /Alex/ })).toBeVisible()
  await user.keyboard('team.')
  await waitFor(() => expect(screen.queryByRole('option', { name: /Alex/ })).toBeNull())
  expect(screen.getByRole('option', { name: /andrea@team\.first\.example/ })).toBeVisible()
  const second = screen.getByRole('option', { name: /andrea@team\.second\.example/ })
  expect(second).toBeVisible()
  fireEvent.click(second)
  await user.click(screen.getByRole('button', { name: 'Send' }))
  expect(send).toHaveBeenCalledWith(expect.objectContaining({ body: '[[user:second]] ' }))
})
