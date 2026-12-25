import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServerAgentsPage from './ServerAgentsPage'
import { showPage } from './testPage'

vi.mock('@/features/pages/editor/GuideEditor', () => ({
  default: ({ onChange }: { onChange?: (content: object) => void }) => (
    <button type="button" onClick={() => onChange?.({ type: 'doc', content: [] })}>
      editor
    </button>
  ),
}))

const settings = { ask_agent_mode: true, mcp_enabled: true }
const guide = {
  markdown: 'One\n\nTwo',
  content: {},
  max_length: 8000,
  edited_at: '2026-12-01T10:00:00Z',
  edited_by: { id: 'u2', name: 'Omar' },
}
const report = {
  id: 'f1',
  kind: 'missing_tool',
  description: 'It wanted to move <b>three</b> rows',
  attempt: 'tidying a table.',
  tool: 'move_row',
  token_id: 'abcdef0123456789',
  client_name: 'Desk',
  user_name: 'Omar',
  created_at: '2026-12-01T10:00:00Z',
  done: false,
  done_at: null,
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show() {
  return showPage(ServerAgentsPage, {
    'GET instance/settings': settings,
    'PATCH instance/settings': (body: unknown) => ({ ...settings, ...(body as object) }),
    'GET instance/agent-guide': guide,
    'POST instance/agent-guide/preview': { markdown: 'Draft', content: {}, length: 5 },
    'GET instance/mcp-feedback': { items: [report], total: 1 },
    'PATCH instance/mcp-feedback/f1': { ...report, done: true },
  })
}

it('asks before turning the connection off', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /^Advanced/ }))
  const connection = screen.getByRole('switch', { name: 'Connection for assistants' })
  await waitFor(() => expect(connection).toBeEnabled())
  await userEvent.click(connection)
  const dialog = await screen.findByRole('dialog', { name: 'Turn the connection off?' })
  expect(sent).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ mcp_enabled: false }))
})

it('shows a report as plain text and closes it', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /1 to read/ }))
  expect(await screen.findByText('It wanted to move <b>three</b> rows')).toBeInTheDocument()
  expect(screen.getByText(/Desk, for Omar/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: /^Done:/ }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ done: true }))
})

it('keeps instructions not saved yet when their line closes', async () => {
  show()
  const line = await screen.findByRole('button', { name: /2 lines, they read them/ })
  await userEvent.click(line)
  expect(await screen.findByText(/Changed by Omar/)).toBeInTheDocument()
  await userEvent.click(await screen.findByRole('button', { name: 'editor' }))
  expect(screen.getByText('Not saved yet')).toBeInTheDocument()
  await userEvent.click(line)
  await userEvent.click(line)
  expect(await screen.findByText('Not saved yet')).toBeInTheDocument()
})
