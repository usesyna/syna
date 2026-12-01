import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it } from 'vitest'
import type { Schemas } from '@/api/client'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { SiteDatabase, SiteRowProperties } from './SiteDatabase'
import { sitePath } from './api'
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
  name_hidden: false,
  type,
  width: null,
  wrap_limit: null,
  date_format: null,
  time_format: null,
  ...layout,
})

const cell = (text: string | null, fields?: Partial<Cell>): Cell => ({
  text,
  color: null,
  target: null,
  placeholder: false,
  status_group: null,
  ...fields,
})

function table(columns: Column[], cells: Record<string, Cell[]>) {
  const view: SiteView = {
    id: 'table',
    name: 'Speakers',
    layout: 'table',
    card_size: 'medium',
    row_open: 'center',
    page_id: null,
    columns,
    groups: [{ name: null, rows: [{ id: 'speaker', cells }] }],
  }
  return database([view])
}

function database(views: SiteView[]) {
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <SiteDatabase views={views} itemHref={(id) => sitePath('conference', id)} />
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

it('limits vertical table scrolling and sticky headers to desktop', () => {
  table([column('title', 'Name', 'title'), column('notes', 'Notes', 'text')], {})
  const scroll = screen.getByRole('region', { name: 'Speakers table scroll area' })
  expect(scroll).toHaveClass(
    'overflow-x-auto',
    'overflow-y-hidden',
    'lg:max-h-[65dvh]',
    'lg:overflow-y-auto',
  )
  const header = within(scroll).getByRole('columnheader', { name: 'Notes' })
  expect(header).toHaveClass('lg:sticky', 'lg:top-0')
  expect(header).not.toHaveClass('sticky', 'top-0')
  Object.defineProperties(scroll, {
    clientWidth: { value: 288 },
    scrollWidth: { value: 920 },
  })
  fireEvent.scroll(scroll)
  expect(scroll).toHaveAttribute('tabindex', '0')
})

it('renders status, date, and true, false and unset checkboxes', () => {
  table(
    [
      column('title', 'Name', 'title'),
      column('status', 'Status', 'status'),
      column('confirmed', 'Confirmed', 'checkbox'),
      column('paid', 'Paid', 'checkbox'),
      column('recorded', 'Recorded', 'checkbox'),
      column('date', 'Date', 'date', { date_format: 'full' }),
      column('notes', 'Notes', 'text'),
    ],
    {
      title: [cell('Ada', { target: 'speaker' })],
      status: [cell('Ready', { color: 'green', status_group: 'complete' })],
      confirmed: [cell('✓')],
      paid: [cell('—')],
      recorded: [cell('')],
      date: [cell('2026-11-17 - 2026-11-20')],
    },
  )
  const scroll = screen.getByRole('region', { name: 'Speakers table scroll area' })
  expect(within(scroll).getByRole('table', { name: 'Speakers' })).toBeVisible()
  expect(
    within(scroll).getByRole('columnheader', { name: 'Date' }).querySelector('svg'),
  ).toBeTruthy()
  expect(screen.getByText('Ready').parentElement).toHaveClass('rounded-full', 'bg-success-soft')
  expect(screen.getByRole('img', { name: 'Checked' })).toHaveClass('bg-secondary')
  const unchecked = screen.getAllByRole('img', { name: 'Not checked' })
  expect(unchecked).toHaveLength(2)
  for (const glyph of unchecked) expect(glyph).toHaveClass('border-border-control')
  expect(screen.getByText('Nov 17, 2026 → Nov 20, 2026')).toBeVisible()
  expect(screen.getByText('—')).toHaveClass('text-fg-subtle')
})

it('shows published board columns and switches to the published list', async () => {
  const user = userEvent.setup()
  const board: SiteView = {
    id: 'board',
    name: 'Schedule',
    layout: 'board',
    card_size: 'medium',
    row_open: 'center',
    page_id: null,
    columns: [column('title', 'Name', 'title')],
    groups: [
      {
        name: 'Morning',
        rows: [{ id: 'ada', cells: { title: [cell('Ada', { target: 'ada' })] } }],
      },
      { name: 'Afternoon', rows: [] },
    ],
  }
  database([board, { ...board, id: 'list', name: 'Speakers', layout: 'list' }])
  const boardScroll = screen.getByRole('region', { name: 'Scroll Schedule horizontally' })
  const morning = within(boardScroll).getByRole('region', { name: 'Morning' })
  expect(morning).toHaveAttribute('style', 'width: min(272px, 85cqi);')
  expect(within(morning).getByRole('link', { name: 'Ada' })).toBeVisible()
  expect(within(boardScroll).getByRole('region', { name: 'Afternoon' })).toHaveTextContent(
    'No rows in this view.',
  )
  await user.selectOptions(screen.getByRole('combobox', { name: 'Database views' }), 'Speakers')
  expect(boardScroll).not.toBeInTheDocument()
  expect(within(screen.getByRole('region', { name: 'Morning' })).getByRole('list')).toBeVisible()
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
        itemHref={(id) => sitePath('conference', id)}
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

it('names no column after a database it does not serve', () => {
  const stage = column('stage', 'Stage', 'status')
  const board: SiteView = {
    id: 'board',
    name: 'Board',
    layout: 'board',
    card_size: 'medium',
    row_open: 'center',
    page_id: null,
    columns: [
      column('title', 'Name', 'title'),
      stage,
      column('outside', '', 'relation', { name_hidden: true }),
    ],
    groups: [
      {
        name: 'Doing',
        rows: [
          {
            id: 'talk',
            cells: {
              title: [cell('Keynote', { target: 'talk' })],
              stage: [cell('Doing')],
              outside: [cell(null, { placeholder: true })],
            },
          },
        ],
      },
    ],
  }
  database([board])
  const card = screen.getByRole('listitem')
  expect(within(card).getByText('Relation')).toBeInTheDocument()
  expect(within(card).queryByText('OutsideInventory')).not.toBeInTheDocument()
})

it('shows the view of a block only in that block, alone', () => {
  const view = (id: string, name: string, pageId: string | null): SiteView => ({
    id,
    name,
    layout: 'table',
    card_size: 'medium',
    row_open: 'center',
    page_id: pageId,
    columns: [column('title', 'Name', 'title')],
    groups: [{ name: null, rows: [{ id, cells: { title: [cell(`Row of ${name}`)] } }] }],
  })
  const views = [view('all', 'All', null), view('open', 'Open', null), view('own', 'Mine', 'page')]
  const shown = (initialView?: string) =>
    render(
      <MemoryRouter>
        <TooltipProvider>
          <SiteDatabase
            views={views}
            initialView={initialView}
            itemHref={(id) => sitePath('conference', id)}
          />
        </TooltipProvider>
      </MemoryRouter>,
    )

  const database = shown()
  expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['All', 'Open'])
  database.unmount()
  shown('own')
  expect(screen.queryByRole('combobox')).toBeNull()
  expect(screen.getByText('Row of Mine')).toBeVisible()
})
