import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { rememberSignedInAccount } from '@/api/accountHistory'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Attachment, Conversation } from '../api'
import type { RunResult } from '../commands/useSlashCommands'
import type { PeopleDirectory } from '../people'
import { Composer } from './Composer'
import type { Outgoing } from './Composer'
import { draftKey, mergedDraftKey, readDraft, writeDraft } from './drafts'
import { blocksToMarkdown, markdownToBlocks } from './markdown'
import type { Block } from './markdown'
import type { MessageEditor } from './schema'

const { schedule, runCommand, uploadAttachment, tools } = vi.hoisted(() => ({
  tools: { model: false },
  schedule: vi.fn(),
  runCommand: vi.fn(),
  uploadAttachment: vi.fn(),
}))
const sendAt = new Date('2026-12-01T09:00:00Z')

vi.mock('../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api')>()),
  uploadAttachment,
}))
vi.mock('../scheduled/useScheduleSender', () => ({
  useScheduleSender: () => ({ zone: 'UTC', send: schedule }),
}))
vi.mock('../scheduled/ScheduleMenu', () => ({
  ScheduleMenu: ({ disabled, onPick }: { disabled: boolean; onPick: (at: Date) => void }) => (
    <button disabled={disabled} onClick={() => onPick(sendAt)}>
      Schedule
    </button>
  ),
}))
vi.mock('../commands/useSlashCommands', () => ({
  useSlashCommands: () => ({ commands: [], run: runCommand }),
}))
vi.mock('@/api/RealtimeProvider', () => ({ useRealtimeSend: () => () => {} }))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ role: 'guest' }),
}))
vi.mock('@/lib/toast', () => ({ useToast: () => () => {} }))
vi.mock('../message/Translation', () => ({ useLanguageTools: () => tools.model }))
// Its window is drawn elsewhere in the page, and is still a child of the composer for React.
vi.mock('./WritingButton', () => ({
  WritingButton: () => createPortal(<input aria-label="Say what to change" />, document.body),
}))
vi.mock('@/features/files/useUploadLimit', () => ({ useUploadLimit: () => 25 * 1024 * 1024 }))
vi.mock('./menus', () => ({ ComposerMenus: () => null }))
vi.mock('../emoji/EmojiPicker', () => ({
  EmojiPicker: ({ children }: { children: ReactNode }) => children,
}))
// Drive the real editor document through an input because jsdom cannot edit contenteditable.
vi.mock('@blocknote/mantine', () => ({
  BlockNoteView: ({
    editor,
    editable,
    onChange,
  }: {
    editor: MessageEditor
    editable: boolean
    onChange: () => void
  }) => {
    useEffect(() => editor.onChange(onChange), [editor, onChange])
    return (
      <input
        aria-label="Message"
        readOnly={!editable}
        value={blocksToMarkdown(editor.document as unknown as Block[])}
        onChange={({ target }) =>
          editor.replaceBlocks(editor.document, [{ type: 'paragraph', content: target.value }])
        }
      />
    )
  },
}))

const conversation = { id: 'shared-channel', kind: 'channel' } as Conversation
const key = draftKey('first', conversation.id)

function composer(me = 'first', props?: Partial<ComponentProps<typeof Composer>>) {
  return (
    <TooltipProvider>
      <Composer
        conversation={conversation}
        people={{ me } as PeopleDirectory}
        channels={[]}
        onSend={vi.fn()}
        placeholder="Message"
        {...props}
      />
    </TooltipProvider>
  )
}

function typeMessage(value: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), { target: { value } })
}

function seedDraft(key: string, text: string, filename: string) {
  writeDraft(key, {
    blocks: markdownToBlocks(text),
    attachments: [{ id: filename, file_name: filename, content_type: 'text/plain', size_bytes: 5 }],
  })
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  tools.model = false
  localStorage.clear()
})

it('switches visible text and attachments with the account and skips unowned drafts', () => {
  seedDraft(key, 'First account draft', 'private.txt')
  seedDraft(conversation.id, 'Ownerless draft', 'ownerless.txt')
  const view = render(composer())
  expect(screen.getByRole('textbox')).toHaveValue('First account draft')
  expect(screen.getByText('private.txt')).toBeVisible()

  view.rerender(composer('second'))
  expect(screen.getByRole('textbox')).toHaveValue('')
  expect(screen.queryByText('private.txt')).toBeNull()
  expect(screen.queryByText('ownerless.txt')).toBeNull()
  expect(readDraft(draftKey('second', conversation.id))).toBeNull()

  view.rerender(composer())
  expect(screen.getByRole('textbox')).toHaveValue('First account draft')
  expect(screen.getByText('private.txt')).toBeVisible()
})

it('adopts attributable legacy channel, reply and merged drafts on opening', () => {
  const source = 'original-dm'
  const reply = `${conversation.id}:root`
  localStorage.setItem('syna.auth.lastAccount', 'first')
  seedDraft(conversation.id, 'Legacy channel draft', 'channel.txt')
  seedDraft(source, 'Legacy DM draft', 'dm.txt')
  writeDraft(reply, {
    owner: 'second',
    blocks: markdownToBlocks('Legacy reply'),
    attachments: [],
  })

  // A different account signing in first after the upgrade cannot claim the old draft.
  rememberSignedInAccount('second')
  const view = render(composer('second'))
  expect(screen.getByRole('textbox')).toHaveValue('')
  expect(readDraft(conversation.id)).not.toBeNull()

  rememberSignedInAccount('first')
  view.rerender(composer())
  expect(screen.getByRole('textbox')).toHaveValue('Legacy channel draft')
  expect(readDraft(key)?.attachments[0]?.id).toBe('channel.txt')
  expect(readDraft(conversation.id)).toBeNull()

  view.rerender(composer('first', { rootId: 'root' }))
  expect(screen.getByRole('textbox')).toHaveValue('')
  view.rerender(composer('second', { rootId: 'root' }))
  expect(screen.getByRole('textbox')).toHaveValue('Legacy reply')
  expect(readDraft(draftKey('second', conversation.id, 'root'))).not.toBeNull()
  expect(readDraft(reply)).toBeNull()

  const merged = mergedDraftKey('first', 'group')
  view.rerender(
    composer('first', {
      mergedDraft: { key: merged, me: 'first', sources: [source], legacyKeys: [] },
    }),
  )
  expect(screen.getByRole('textbox')).toHaveValue('Legacy DM draft')
  expect(readDraft(merged)?.attachmentOwners).toEqual({ 'dm.txt': source })
  expect(readDraft(source)).toBeNull()
})

it('never guesses the owner of a legacy draft from per-account keys', () => {
  localStorage.setItem('syna.sidebar.recent.first', '[]')
  seedDraft(conversation.id, 'Someone else wrote this', 'theirs.txt')

  rememberSignedInAccount('second')
  render(composer('second'))
  expect(screen.getByRole('textbox')).toHaveValue('')
  expect(screen.queryByText('theirs.txt')).toBeNull()
  expect(readDraft(conversation.id)).not.toBeNull()
})

it('keeps live text after a rejected write and clears the warning when retry succeeds', async () => {
  const preference = 'syna.palette'
  const otherKey = draftKey('second', conversation.id)
  localStorage.setItem(preference, 'plum')
  seedDraft(otherKey, 'Other account draft', 'other.txt')
  const setItem = Storage.prototype.setItem
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('Storage is full', 'QuotaExceededError')
  })
  render(composer())
  typeMessage('Still in the editor')

  expect(await screen.findByRole('status')).toHaveTextContent('Draft not saved on this device.')
  expect(screen.getByRole('textbox')).toHaveValue('Still in the editor')
  expect(readDraft(key)).toBeNull()
  expect(localStorage.getItem(preference)).toBe('plum')

  write.mockImplementation(setItem)
  fireEvent.click(screen.getByRole('button', { name: 'Retry saving draft' }))
  expect(screen.queryByRole('status')).toBeNull()
  expect(blocksToMarkdown((readDraft(key)?.blocks ?? []) as Block[])).toBe('Still in the editor')
  expect(localStorage.getItem(preference)).toBe('plum')
  expect(readDraft(otherKey)?.attachments[0]?.file_name).toBe('other.txt')
})

it.each([true, false])(
  'schedules the captured message and clears only an unchanged draft (later edit: %s)',
  async (edit) => {
    let finish!: (ok: boolean) => void
    schedule.mockReturnValueOnce(
      new Promise<boolean>((resolve) => {
        finish = resolve
      }),
    )
    render(composer())
    typeMessage('Scheduled text')
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }))
    expect(schedule).toHaveBeenLastCalledWith(
      expect.objectContaining<Partial<Outgoing>>({ body: 'Scheduled text', attachments: [] }),
      sendAt,
      expect.any(Function),
      expect.any(Function),
    )

    const textbox = screen.getByRole('textbox')
    expect(textbox).not.toHaveAttribute('readonly')
    if (edit) typeMessage('Scheduled text with more edits')
    await act(async () => finish(true))

    expect(textbox).toHaveValue(edit ? 'Scheduled text with more edits' : '')
    if (edit) {
      await waitFor(() =>
        expect(blocksToMarkdown((readDraft(key)?.blocks ?? []) as Block[])).toBe(
          'Scheduled text with more edits',
        ),
      )
    } else {
      expect(readDraft(key)).toBeNull()
    }
  },
)

it('keeps later edits and files while dropping attachments already scheduled', async () => {
  let finish!: (ok: boolean) => void
  schedule.mockReturnValueOnce(
    new Promise<boolean>((resolve) => {
      finish = resolve
    }),
  )
  const attachment: Attachment = {
    id: 'new-file',
    file_name: 'later.txt',
    content_type: 'text/plain',
    size_bytes: 5,
  }
  uploadAttachment.mockResolvedValueOnce(attachment)
  seedDraft(key, 'Scheduled text', 'submitted.txt')
  const { container } = render(composer())
  fireEvent.click(screen.getByRole('button', { name: 'Schedule' }))
  typeMessage('Later text')
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [new File(['later'], attachment.file_name)] },
  })
  await act(async () => finish(true))

  expect(schedule.mock.lastCall?.[0].attachments).toMatchObject([{ id: 'submitted.txt' }])
  expect(screen.getByRole('textbox')).toHaveValue('Later text')
  expect(screen.queryByText('submitted.txt')).toBeNull()
  expect(screen.getByText(attachment.file_name)).toBeVisible()
  expect(readDraft(key)?.attachments).toEqual([attachment])
})

it('keeps later edits when a slash command completes', async () => {
  let finish!: (result: RunResult) => void
  runCommand.mockReturnValueOnce(
    new Promise<RunResult>((resolve) => {
      finish = resolve
    }),
  )
  render(composer())
  typeMessage('/topic original')
  const textbox = screen.getByRole('textbox')
  expect(textbox).toHaveValue('/topic original')
  fireEvent.keyDown(textbox, { key: 'Enter' })
  expect(runCommand).toHaveBeenCalledWith('/topic original')
  typeMessage('The next draft')

  await act(async () => finish({ kind: 'done' }))

  expect(screen.getByRole('textbox')).toHaveValue('The next draft')
})

it('sends on Enter from the text only, not from a window or a button of the composer', () => {
  tools.model = true
  const onSend = vi.fn()
  render(composer('first', { onSend }))
  typeMessage('Not yet')
  const asking = screen.getByRole('textbox', { name: 'Say what to change' })
  expect(fireEvent.keyDown(asking, { key: 'Enter' })).toBe(true)
  expect(fireEvent.keyDown(asking, { key: 'Enter', shiftKey: true })).toBe(true)
  const attach = screen.getByRole('button', { name: /attach/i })
  expect(fireEvent.keyDown(attach, { key: 'Enter' })).toBe(true)
  expect(onSend).not.toHaveBeenCalled()
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), { key: 'Enter' })
  expect(onSend).toHaveBeenCalledOnce()
})
