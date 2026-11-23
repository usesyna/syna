import { BlockNoteEditor } from '@blocknote/core'
import { BlockNoteView } from '@blocknote/mantine'
import { _prosemirrorJSONToBlocks } from '@blocknote/core/yjs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { selectedCommentBlock } from '@/features/comments/anchor'
import i18n from '@/i18n'
import { PageFileCard } from './PageFileBlock'
import { pageExtensions, pageSchema } from './schema'

const { draw, load } = vi.hoisted(() => ({
  load: vi.fn(async () => ({
    numPages: 4,
    getPage: async () => ({ getViewport: () => ({ width: 600, height: 800 }) }),
    getData: async () => new TextEncoder().encode('%PDF-1.4'),
  })),
  draw: vi.fn(
    async (
      _pdf: unknown,
      _page: number,
      pixels: number,
      _signal: AbortSignal,
      onRatio: (ratio: number) => void,
    ) => {
      onRatio(4 / 3)
      const canvas = document.createElement('canvas')
      canvas.width = pixels
      canvas.height = Math.round((pixels * 4) / 3)
      return canvas
    },
  ),
}))
vi.mock('./renderPdfThumbnail', () => ({ loadPdf: load, drawPdfPage: draw }))

const id = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
const metadataPath = `/api/v1/attachments/${id}`
const url = `${metadataPath}/content`
const fetchFile = vi.fn<typeof fetch>()
const observed = new Map<Element, (visible: boolean) => void>()

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

beforeEach(() => {
  fetchFile.mockReset()
  draw.mockClear()
  load.mockClear()
  observed.clear()
  vi.stubGlobal('fetch', fetchFile)
  vi.stubGlobal('devicePixelRatio', 2)
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  )
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      private callback: IntersectionObserverCallback
      private targets = new Set<Element>()
      constructor(callback: IntersectionObserverCallback) {
        this.callback = callback
      }
      observe(target: Element) {
        this.targets.add(target)
        observed.set(target, (isIntersecting) =>
          this.callback(
            [{ target, isIntersecting } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          ),
        )
      }
      unobserve(target: Element) {
        this.targets.delete(target)
        observed.delete(target)
      }
      disconnect() {
        this.targets.forEach((target) => observed.delete(target))
      }
    },
  )
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640)
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(480)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D)
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function renderWithQueries(content: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{content}</TooltipProvider>
    </QueryClientProvider>,
  )
}

function renderCard(name: string, showFilePreview?: boolean) {
  return renderWithQueries(
    <PageFileCard
      url={url}
      name={name}
      caption="Attachment caption"
      showFilePreview={showFilePreview}
    />,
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

function intersect(target: Element, visible = true) {
  const signal = observed.get(target)
  expect(signal).toBeDefined()
  act(() => signal?.(visible))
}

async function showInline(container: HTMLElement) {
  await screen.findByRole('button', { name: 'Quick Look: report.pdf' })
  const preview = container.querySelector('.syna-inline-pdf')!
  intersect(preview, false)
  expect(load).not.toHaveBeenCalled()
  intersect(preview)
  await screen.findByText('PDF · 3.2 kB · 4 pages')
  return preview
}

describe('PageFileCard', () => {
  it('renders a column-width preview at device resolution and flips cached pages', async () => {
    metadata('report.pdf', 'application/pdf')
    const { container } = renderCard('report.pdf')
    const preview = await showInline(container)
    expect(draw).not.toHaveBeenCalled()
    expect(preview).toHaveClass('syna-inline-pdf-cropped')
    intersect(preview.firstElementChild!)
    const first = await screen.findByRole('img', { name: 'PDF page 1' })
    expect(first).toHaveAttribute('width', '1280')
    expect(first.parentElement).toHaveStyle({ width: '640px' })
    expect(screen.getByLabelText('Current page')).toHaveTextContent('1 / 4')

    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    expect(screen.getByLabelText('Current page')).toHaveTextContent('2 / 4')
    intersect(preview.firstElementChild!)
    expect(await screen.findByRole('img', { name: 'PDF page 2' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Previous page' }))
    intersect(preview.firstElementChild!)
    expect(await screen.findByRole('img', { name: 'PDF page 1' })).toBeVisible()
    expect(draw.mock.calls.map(([, page]) => page)).toEqual([1, 2])
  })

  it('keeps the preview-off card full width and leaves the renderer idle', async () => {
    metadata('report.pdf', 'application/pdf')
    const { container } = renderCard('report.pdf', false)
    expect(await screen.findByText('PDF · 3.2 kB')).toBeVisible()
    expect(container.querySelector('[data-page-file-card]')).toHaveClass('w-full')
    expect(container.querySelector('[data-page-file-card]')).not.toHaveClass('max-w-lg')
    expect(container.querySelector('.syna-inline-pdf')).toBeNull()
    expect(observed.size).toBe(0)
    expect(load).not.toHaveBeenCalled()
  })

  it('keeps other files compact with type, size, full name and download', async () => {
    metadata('ledger.csv', 'text/csv')
    renderCard('ledger.csv')
    expect(await screen.findByText('Spreadsheet (CSV) · 3.2 kB')).toBeVisible()
    expect(screen.getByTitle('ledger.csv')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Download ledger.csv' })).toHaveAttribute('href', url)
    expect(observed.size).toBe(0)
  })

  it('opens Quick Look on click, lazily renders pages, navigates and zooms', async () => {
    metadata('report.pdf', 'application/pdf')
    renderCard('report.pdf', false)
    const user = userEvent.setup()
    const open = await screen.findByRole('button', { name: 'Quick Look: report.pdf' })
    await user.click(open)
    const dialog = screen.getByRole('dialog', { name: 'report.pdf' })
    const viewer = within(dialog)
    const pages = await viewer.findByLabelText('Document pages')
    expect(draw).not.toHaveBeenCalled()
    intersect(pages.firstElementChild!.firstElementChild!.firstElementChild!)
    expect(await viewer.findByRole('img', { name: 'PDF page 1' })).toBeVisible()
    expect(viewer.queryByRole('img', { name: 'PDF page 4' })).toBeNull()
    await user.keyboard('{ArrowRight}{PageDown}')
    expect(viewer.getByLabelText('Current page')).toHaveTextContent('3 / 4')
    await user.keyboard('{PageUp}')
    expect(viewer.getByLabelText('Current page')).toHaveTextContent('2 / 4')
    await user.keyboard('{Control>}{=}{/Control}')
    expect(viewer.getByLabelText('Zoom', { exact: true })).toHaveTextContent('125%')
    await user.click(viewer.getByRole('button', { name: 'Zoom out' }))
    expect(viewer.getByLabelText('Zoom', { exact: true })).toHaveTextContent('100%')
    await user.keyboard('{Meta>}0{/Meta}')
    expect(viewer.getByRole('button', { name: 'Fit page' })).toHaveAttribute('aria-pressed', 'true')
    await user.keyboard('{Escape}')
    expect(dialog).not.toBeInTheDocument()
    await waitFor(() => expect(open).toHaveFocus())
  })

  it('cancels an in-flight page render when Quick Look closes', async () => {
    metadata('report.pdf', 'application/pdf')
    let renderSignal: AbortSignal | undefined
    draw.mockImplementationOnce((_pdf, _page, _pixels, signal) => {
      renderSignal = signal
      return new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason), { once: true })
      })
    })
    renderCard('report.pdf', false)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Quick Look: report.pdf' }))
    const pages = await screen.findByLabelText('Document pages')
    intersect(pages.firstElementChild!.firstElementChild!.firstElementChild!)
    await waitFor(() => expect(renderSignal?.aborted).toBe(false))
    await user.keyboard('{Escape}')
    expect(renderSignal?.aborted).toBe(true)
  })

  it.each(['Enter', 'Space'])(
    'opens Quick Look with %s from a selected file block',
    async (key) => {
      metadata('report.pdf', 'application/pdf')
      const editor = BlockNoteEditor.create({
        schema: pageSchema,
        extensions: pageExtensions,
        initialContent: [
          {
            id: 'file-block',
            type: 'file',
            props: { url, name: 'report.pdf', showFilePreview: false },
          },
        ],
      })
      renderWithQueries(<BlockNoteView editor={editor} formattingToolbar={false} />)
      await screen.findByRole('button', { name: 'Quick Look: report.pdf' })
      act(() => {
        editor.setTextCursorPosition('file-block')
        editor.focus()
      })
      expect(selectedCommentBlock(editor)).toBe('file-block')
      const user = userEvent.setup()
      await user.keyboard(key === 'Space' ? ' ' : '{Enter}')
      expect(screen.getByRole('dialog', { name: 'report.pdf' })).toBeVisible()
      await user.keyboard(' ')
      expect(screen.queryByRole('dialog')).toBeNull()
      await waitFor(() => expect(editor.domElement).toHaveFocus())
      expect(selectedCommentBlock(editor)).toBe('file-block')
    },
  )

  it('shows the restricted placeholder without file details, actions or a PDF request', async () => {
    fetchFile.mockResolvedValueOnce(Response.json({}, { status: 404 }))
    renderCard('restricted.pdf')
    expect(await screen.findByText('File unavailable')).toBeVisible()
    expect(screen.queryByText('restricted.pdf')).not.toBeInTheDocument()
    expect(screen.queryByText('Attachment caption')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(observed.size).toBe(0)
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
