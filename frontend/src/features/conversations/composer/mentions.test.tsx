import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Conversation, WorkspaceMember } from '../api'
import type { PeopleDirectory } from '../people'
import { Composer } from './Composer'

const workspace = vi.hoisted(() => ({ role: 'member' }))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => workspace,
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
vi.mock('../groups', () => ({ useMentionGroups: () => ({ data: [] }) }))
vi.mock('@/features/snippets/api', () => ({ useFindSnippets: () => async () => [] }))
vi.mock('../message/Translation', () => ({ useLanguageTools: () => false }))
vi.mock('@/features/files/useUploadLimit', () => ({ useUploadLimit: () => 25 * 1024 * 1024 }))
vi.mock('@/features/workspaceAgents/api', () => ({
  useAgents: () => ({ isLoading: false }),
  useCallableAgents: () => [],
}))
vi.mock('@/features/bots/api', () => ({ useConversationBots: () => ({ data: [] }) }))
vi.mock('../people', () => ({ usePeopleDirectory: () => ({ name: () => 'Andrea Rossi' }) }))

async function mentionSecondNamesake(role: 'member' | 'guest') {
  workspace.role = role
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
          // A guest's contacts carry no address.
          email:
            role === 'guest'
              ? ''
              : id === 'third'
                ? 'alex@example.com'
                : `andrea@team.${id}.example`,
          status: 'active',
        }) as WorkspaceMember,
    ),
    status: () => null,
    presence: () => 'offline',
    paused: () => null,
    timeZone: () => null,
  } satisfies PeopleDirectory
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <Composer
          conversation={{ id: 'channel', kind: 'channel' } as Conversation}
          people={people}
          channels={[]}
          placeholder="Message"
          onSend={send}
        />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  await user.click(screen.getByRole('button', { name: 'Mention someone or something' }))
  const namesakes = await screen.findAllByRole('option', { name: /Andrea Rossi/ })
  expect(namesakes).toHaveLength(2)
  if (role === 'guest') {
    for (const option of namesakes) expect(option.textContent).not.toMatch(/\S+@\S+/)
  }
  expect(screen.getByRole('option', { name: /Alex/ })).toBeVisible()
  await user.keyboard(role === 'guest' ? 'second' : 'team.')
  await waitFor(() => expect(screen.queryByRole('option', { name: /Alex/ })).toBeNull())
  const options = screen.getAllByRole('option', { name: /Andrea Rossi/ })
  if (role === 'guest') {
    expect(options).toHaveLength(1)
    expect(options[0]?.textContent).not.toMatch(/\S+@\S+/)
  } else {
    expect(screen.getByRole('option', { name: /andrea@team\.first\.example/ })).toBeVisible()
  }
  const second =
    role === 'guest'
      ? options[0]!
      : screen.getByRole('option', { name: /andrea@team\.second\.example/ })
  expect(second).toBeVisible()
  fireEvent.click(second)
  await user.click(screen.getByRole('button', { name: 'Send' }))
  expect(send).toHaveBeenCalledWith(expect.objectContaining({ body: '[[user:second]] ' }))
}

it('lets a member find the second namesake by email and sends that account’s mention', () =>
  mentionSecondNamesake('member'))

it('lets a guest choose between namesakes by contact id without any address showing', () =>
  mentionSecondNamesake('guest'))
