import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it } from 'vitest'
import type { Schemas } from '@/api/client'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { SiteDatabase, SiteRowProperties } from './SiteDatabase'
import type { SiteView } from './api'

type Column = Schemas['SiteColumn']
type Cell = Schemas['SiteCell']

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

const column = (
  id: string,
  name: string,
  type: Column['type'],
  layout?: Partial<Column>,
): Column => ({
  id,
  name,
  type,
  width: null,
  wrap_limit: null,
  ...layout,
})

const cell = (text: string | null, fields?: Partial<Cell>): Cell => ({
  text,
  color: null,
  target: null,
  placeholder: false,
  ...fields,
})

function table(columns: Column[], cells: Record<string, Cell[]>) {
  const view: SiteView = {
    id: 'table',
    name: 'Speakers',
    layout: 'table',
    card_size: 'medium',
    columns,
    groups: [{ name: null, rows: [{ id: 'speaker', cells }] }],
  }
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <SiteDatabase views={[view]} slug="conference" />
      </TooltipProvider>
    </MemoryRouter>,
  )
}

it('uses saved widths, type defaults and minimums, and applies per-column wrap limits', () => {
  const note = 'A long speaker biography with enough words to wrap over several lines.'
  const { container } = table(
    [
      column('title', 'Name', 'title', { width: 320 }),
      column('company', 'Company', 'text'),
      column('room', 'Room', 'number', { width: 40 }),
      column('notes', 'Notes', 'text', { width: 360, wrap_limit: 2 }),
    ],
    {
      title: [cell('Ada', { target: 'speaker' })],
      company: [cell('Analytical Engines')],
      notes: [cell(note)],
    },
  )
  expect(Array.from(container.querySelectorAll('col'), (col) => col.style.width)).toEqual([
    'min(320px, 50cqi)',
    '240px',
    '80px',
    '360px',
  ])
  expect(screen.getByRole('rowheader', { name: 'Ada' })).toHaveClass('sticky')
  expect(screen.getByText('Analytical Engines')).toHaveClass('truncate')
  expect(screen.getByText(note)).toHaveClass('line-clamp-2')
  expect(screen.getByText(note)).toHaveAttribute('title', note)
  expect(screen.getByText(note)).toHaveAttribute('tabindex', '0')
})

it('shows separate chips, counts only additional public values and keeps placeholders unlinked', () => {
  table(
    [
      column('title', 'Name', 'title'),
      column('talks', 'Talks', 'relation'),
      column('topics', 'Topics', 'multi_select'),
      column('team', 'Team', 'person'),
      column('files', 'Files', 'files'),
    ],
    {
      title: [cell('Ada', { target: 'speaker' })],
      talks: [
        cell('Analysis', { target: 'analysis' }),
        cell('Math', { target: 'math' }),
        cell('Logic', { target: 'logic' }),
        cell(null, { placeholder: true }),
      ],
      topics: [cell('Science', { color: 'green' }), cell('History'), cell('Art'), cell('Design')],
      team: [cell(null, { placeholder: true })],
      files: [cell(null, { placeholder: true })],
    },
  )
  const [, talks, topics, team, files] = screen.getByRole('row', { name: /^Ada/ }).children
  const talk = within(talks as HTMLElement)
  expect(talk.getByRole('link', { name: 'Analysis' })).toHaveAttribute(
    'href',
    '/s/conference/analysis',
  )
  expect(talk.getByRole('link', { name: 'Math' })).toHaveClass('rounded-xs')
  expect(talk.getByText('Private content').closest('a')).toBeNull()
  expect(talk.getByRole('button', { name: '1 more value' })).toHaveTextContent('+1')
  expect(talk.queryByRole('link', { name: 'Logic' })).not.toBeInTheDocument()
  const topic = within(topics as HTMLElement)
  expect(topic.getByText('Science').parentElement).toHaveClass('bg-success-soft')
  expect(topic.getByText('History').parentElement).toHaveClass('rounded-xs')
  expect(topic.getByRole('button', { name: '2 more values' })).toHaveTextContent('+2')
  for (const placeholder of [team, files]) {
    expect(
      within(placeholder as HTMLElement).getByText('Private content').parentElement,
    ).toHaveClass('rounded-xs')
  }
})

it('opens published overflow links and keeps a row link when its title column is hidden', async () => {
  const user = userEvent.setup()
  table([column('talks', 'Talks', 'relation')], {
    talks: [
      cell('Analysis', { target: 'analysis' }),
      cell('Math', { target: 'math' }),
      cell('Logic', { target: 'logic' }),
      cell('Design', { target: 'design' }),
      cell(null, { placeholder: true }),
    ],
  })
  expect(screen.getByRole('link', { name: 'Open row' })).toHaveAttribute(
    'href',
    '/s/conference/speaker',
  )
  const trigger = screen.getByRole('button', { name: '2 more values' })
  trigger.focus()
  await user.keyboard('{Enter}')
  const popover = within(screen.getByRole('dialog', { name: '2 more values' }))
  expect(popover.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
    '/s/conference/logic',
    '/s/conference/design',
  ])
  expect(popover.queryByText('Private content')).not.toBeInTheDocument()
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
})

it('shows all public values and links on the row page', () => {
  render(
    <MemoryRouter>
      <SiteRowProperties
        slug="conference"
        detail={{
          columns: [column('talks', 'Talks', 'relation')],
          cells: {
            talks: ['Analysis', 'Math', 'Logic'].map((name) => cell(name, { target: name })),
          },
        }}
      />
    </MemoryRouter>,
  )
  expect(screen.getAllByRole('link')).toHaveLength(3)
  expect(screen.queryByText(/^\+/)).not.toBeInTheDocument()
})
