import { BlockNoteEditor } from '@blocknote/core'
import { _prosemirrorJSONToBlocks } from '@blocknote/core/yjs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { PageFileCard } from './PageFileBlock'
import { pageSchema } from './schema'

const { draw, loadRenderer } = vi.hoisted(() => {
  const draw = vi.fn(
    async (
      _url: string,
      _canvas: HTMLCanvasElement,
      _signal: AbortSignal,
      onPages: (count: number) => void,
    ) => onPages(2),
  )
  return { draw, loadRenderer: vi.fn(() => ({ drawPdfThumbnail: draw })) }
})
vi.mock('./renderPdfThumbnail', loadRenderer)

const id = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
const metadataPath = `/api/v1/attachments/${id}`
const url = `${metadataPath}/content`
const fetchFile = vi.fn<typeof fetch>()
let intersection: IntersectionObserverCallback
const observe = vi.fn()
const disconnect = vi.fn()

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

beforeEach(() => {
  fetchFile.mockReset()
  observe.mockClear()
  disconnect.mockClear()
  draw.mockClear()
  vi.stubGlobal('fetch', fetchFile)
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(callback: IntersectionObserverCallback) {
        intersection = callback
      }
      observe = observe
      disconnect = disconnect
    },
  )
})

afterEach(() => vi.unstubAllGlobals())

function renderCard(name: string, showFilePreview?: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <PageFileCard
        url={url}
        name={name}
        caption="Attachment caption"
        showFilePreview={showFilePreview}
      />
    </QueryClientProvider>,
  )
}

function metadata(name: string, contentType: string) {
  fetchFile.mockResolvedValueOnce(
    Response.json({
      id,
      file_name: name,
      content_type: contentType,
      size_bytes: 3200,
    }),
  )
}

describe('PageFileCard', () => {
  it('loads the PDF renderer only on intersection and displays the page count', async () => {
    metadata('report.pdf', 'application/pdf')
    renderCard('report.pdf')
    await screen.findByRole('button', { name: 'Open report.pdf' })
    expect(observe).toHaveBeenCalledOnce()
    expect(loadRenderer).not.toHaveBeenCalled()
    expect(
      fetchFile.mock.calls.map(([request]) => new URL((request as Request).url).pathname),
    ).toEqual([metadataPath])

    const observer = {} as IntersectionObserver
    act(() => intersection([{ isIntersecting: false } as IntersectionObserverEntry], observer))
    expect(draw).not.toHaveBeenCalled()
    act(() => intersection([{ isIntersecting: true } as IntersectionObserverEntry], observer))
    expect(await screen.findByRole('img', { name: 'First page of the PDF' })).toBeVisible()
    expect(draw).toHaveBeenCalledWith(
      url,
      expect.any(HTMLCanvasElement),
      expect.any(AbortSignal),
      expect.any(Function),
    )
    expect(screen.getByText('PDF · 3.2 kB · 2 pages')).toBeVisible()
  })

  it('renders a PDF in compact mode without scheduling a thumbnail', async () => {
    metadata('report.pdf', 'application/pdf')
    renderCard('report.pdf', false)
    expect(await screen.findByText('PDF · 3.2 kB')).toBeVisible()
    expect(observe).not.toHaveBeenCalled()
    expect(draw).not.toHaveBeenCalled()
  })

  it('renders a compact file with its type, size, full name and download action', async () => {
    metadata('ledger.csv', 'text/csv')
    renderCard('ledger.csv')
    expect(await screen.findByText('Spreadsheet (CSV) · 3.2 kB')).toBeVisible()
    expect(screen.getByTitle('ledger.csv')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Download ledger.csv' })).toHaveAttribute('href', url)
    expect(screen.getByRole('link', { name: 'Download ledger.csv' })).toHaveAttribute(
      'download',
      'ledger.csv',
    )
    expect(observe).not.toHaveBeenCalled()
  })

  it('opens a viewer with Enter and closes it with Escape, restoring focus', async () => {
    metadata('report.txt', 'text/plain')
    fetchFile.mockResolvedValueOnce(new Response('Release checklist'))
    renderCard('report.txt')
    const open = await screen.findByRole('button', { name: 'Open report.txt' })
    const user = userEvent.setup()
    open.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('dialog', { name: 'report.txt' })).toBeVisible()
    expect(await screen.findByText('Release checklist')).toBeVisible()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(open).toHaveFocus())
  })

  it('shows the restricted placeholder without file details, actions or a PDF request', async () => {
    fetchFile.mockResolvedValueOnce(Response.json({}, { status: 404 }))
    renderCard('restricted.pdf')
    expect(await screen.findByText('File unavailable')).toBeVisible()
    expect(screen.queryByText('restricted.pdf')).not.toBeInTheDocument()
    expect(screen.queryByText('Attachment caption')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(observe).not.toHaveBeenCalled()
    expect(fetchFile).toHaveBeenCalledOnce()
  })
})

it('keeps an existing MCP file block and defaults its card preview on', () => {
  const editor = BlockNoteEditor.create({ schema: pageSchema })
  const [file] = _prosemirrorJSONToBlocks(editor, {
    type: 'doc',
    content: [
      {
        type: 'blockGroup',
        content: [
          {
            type: 'blockContainer',
            attrs: { id: 'old-file' },
            content: [
              {
                type: 'file',
                attrs: { url, name: 'report.pdf', caption: 'Caption', showPreview: false },
              },
            ],
          },
        ],
      },
    ],
  })
  expect(file).toMatchObject({
    id: 'old-file',
    type: 'file',
    props: { url, name: 'report.pdf', caption: 'Caption', showFilePreview: true },
  })
})
