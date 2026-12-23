import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { attachmentUrl } from '@/features/pages/page/upload'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { PAGE_COVER, viewConfig } from '../model/types'
import type { Database, Property, QueryResult, Row, View } from '../model/types'
import { initialConfig } from '../view/layouts'
import { ViewControlsContext } from '../viewContext'
import type { ViewControls } from '../viewContext'
import { GalleryView } from './GalleryView'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})

const date = '2026-12-03T10:00:00Z'
const properties: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  { id: 'photos', name: 'Photos', type: 'files', config: {}, deleted_at: null },
]

function row(id: string, cover: Row['cover'], values: Row['values'] = {}): Row {
  return {
    id,
    database_id: 'db',
    project_id: 'project',
    number: null,
    title: id,
    icon: null,
    level_rank: 0,
    version: 1,
    position: 0,
    created_at: date,
    created_by_id: null,
    updated_at: date,
    updated_by_id: null,
    updated_by_agent: null,
    created_by_agent: null,
    trashed_at: null,
    public_form_submission: false,
    cover,
    automation_suggestions: {},
    colors: null,
    values,
  }
}

const photo = { id: 'photo', file_name: 'a.png', content_type: 'image/png', size_bytes: 1 }
const rows = [
  row(
    'Launch',
    { kind: 'image', attachment_id: 'image', token: null, offset: 30 },
    {
      photos: [photo],
    },
  ),
  row('Retreat', { kind: 'token', attachment_id: null, token: 'pine', offset: 50 }),
  row('Plain', null),
]

function setup(cover: string | null) {
  const result: QueryResult = {
    rows,
    users: [],
    total: rows.length,
    next_cursor: null,
    groups: null,
    chart: null,
    filter_revision: null,
  }
  post.mockResolvedValue({ data: result, response: { ok: true } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view: View = {
    id: 'view',
    name: 'Gallery',
    database_id: 'db',
    layout: 'gallery',
    position: 0,
    filter_revision: 0,
    has_missing_properties: false,
    page_id: null,
    config: { cover },
    created_at: date,
    updated_at: date,
  }
  const config = viewConfig(view)
  const context = {
    database: { id: 'db', properties } as Database,
    project: { id: 'project' },
    canEdit: false,
    canEditView: false,
    propertyById: (id: string) => properties.find((property) => property.id === id),
    cells: { locale: 'en', userName: () => undefined, userIdByName: () => undefined },
    me: { id: 'reader', name: 'Reader' },
    learnUsers: () => {},
    openRow: () => {},
    actions: {},
  } as unknown as DatabaseContextValue
  const controls = {
    view,
    spec: { filter: null, sorts: [], group_by: null, search: '' },
    config,
    saved: config,
    visible: properties,
  } as unknown as ViewControls
  const { container } = render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <DatabaseContext.Provider value={context}>
          <ViewControlsContext.Provider value={controls}>
            <GalleryView />
          </ViewControlsContext.Provider>
        </DatabaseContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return container
}

const card = (container: HTMLElement, id: string) =>
  container.querySelector<HTMLElement>(`[data-database-row-id="${id}"]`)!

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
})

it('shows the cover of each row page on its card', async () => {
  const container = setup(PAGE_COVER)
  await screen.findByText('Plain')
  const image = card(container, 'Launch').querySelector('img')!
  expect(image.getAttribute('src')).toBe(attachmentUrl('image'))
  expect(image.style.objectPosition).toBe('50% 30%')
  expect(card(container, 'Retreat').querySelector('[data-cover-token="pine"]')).not.toBeNull()
  expect(card(container, 'Plain').querySelector('img, [data-cover-token]')).toBeNull()
})

it('keeps showing the images of a files property when the gallery uses one', async () => {
  const container = setup('photos')
  await screen.findByText('Plain')
  expect(card(container, 'Launch').querySelector('img')!.getAttribute('src')).toBe(
    attachmentUrl('photo'),
  )
  expect(card(container, 'Retreat').querySelector('[data-cover-token]')).toBeNull()
})

it('starts a new gallery on page covers unless the database has files', () => {
  const plain = { id: 'db', properties: properties.slice(0, 1) } as Database
  expect(initialConfig('gallery', plain).cover).toBe(PAGE_COVER)
  expect(initialConfig('gallery', { id: 'db', properties } as Database).cover).toBe('photos')
})
