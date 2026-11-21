import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { PageEditor } from './schema'
import { PageQuestionCard } from './PageQuestionCard'
import { askPage } from './writingApi'

vi.mock('./writingApi', () => ({ askPage: vi.fn() }))
vi.mock('./writingEditor', () => ({ answerAnchor: () => 'anchor' }))

it.each([
  ['inserts a follow-up after the previous answer without returning to the editor', false],
  ['asks for a fresh proposal before allowing another insertion after undo', true],
] as const)('%s', async (_name, undoFirst) => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const context = { project_id: 'project', level_rank: 0, item_ids: [] }
  const answer = {
    text: 'The launch is on Monday.',
    sources: [],
    material_left_out: false,
    context,
    slot: 'chat' as const,
  }
  vi.mocked(askPage)
    .mockResolvedValueOnce({ ...answer, proposal: 'first', block_id: 'first-block' })
    .mockResolvedValueOnce({ ...answer, proposal: 'fresh', block_id: 'fresh-block' })

  const before = { eq: (other: unknown) => other === before }
  const after = { eq: (other: unknown) => other === after }
  let doc = before
  const undo = vi.fn(() => {
    doc = before
    return true
  })
  const editor = {
    get prosemirrorState() {
      return { doc, selection: { $head: { pos: 1 } } }
    },
    isEditable: true,
    onSelectionChange: () => () => undefined,
    undo,
  } as unknown as PageEditor
  const apply = vi.fn(async () => {
    doc = after
    return undefined
  })
  render(
    <TooltipProvider>
      <PageQuestionCard
        editor={editor}
        pageId="page"
        workspaceSlug="test"
        language="en"
        editable
        levels={[]}
        blocked={null}
        close={vi.fn()}
        apply={apply}
      />
    </TooltipProvider>,
  )
  await user.type(screen.getByRole('textbox'), 'When is the launch?')
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  await user.click(await screen.findByRole('button', { name: 'Insert' }))
  expect(apply).toHaveBeenNthCalledWith(1, 'first', 'anchor')

  if (undoFirst) {
    await user.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(undo).toHaveBeenCalledOnce()
    expect(screen.getByRole('status')).toHaveTextContent('Ask again to get a fresh answer')
    expect(screen.queryByRole('button', { name: 'Insert' })).not.toBeInTheDocument()
    expect(screen.getByRole('textbox')).toHaveValue('When is the launch?')
  } else {
    await user.type(screen.getByRole('textbox'), 'What time?')
  }

  await user.click(screen.getByRole('button', { name: 'Ask' }))
  await user.click(await screen.findByRole('button', { name: 'Insert' }))
  await waitFor(() =>
    expect(apply).toHaveBeenNthCalledWith(2, 'fresh', undoFirst ? 'anchor' : 'first-block'),
  )
})
