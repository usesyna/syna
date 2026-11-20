import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { PageOut } from '../api'
import { coverBackground } from '../coverTokens'
import { PageCover } from './Cover'

const update = vi.fn()
const upload = vi.fn()

vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  useUpdatePage: () => ({ mutate: update, isPending: false }),
  useUploadCover: () => ({ mutate: upload, isPending: false }),
}))

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

beforeEach(() => {
  update.mockReset()
  upload.mockReset()
})

const IMAGE = {
  kind: 'image',
  attachment_id: 'a1',
  token: null,
  offset: 30,
} as const

function show(cover: PageOut['cover'], canEdit: boolean, open = false) {
  const page = { id: 'p1', cover } as PageOut
  return render(
    <TooltipProvider>
      <PageCover page={page} canEdit={canEdit} open={open} onOpenChange={() => {}} />
    </TooltipProvider>,
  )
}

describe('PageCover', () => {
  it('shows nothing for a page without a cover', () => {
    const { container } = show(null, true)
    expect(container).toBeEmptyDOMElement()
  })

  it('draws a built-in cover from the colours of the tokens and gives readers no controls', () => {
    const { container } = show(
      { kind: 'token', attachment_id: null, token: 'pine', offset: 50 },
      false,
    )
    expect(coverBackground('pine')).toContain('var(--identity-1)')
    expect(container.querySelector('[style*="--identity-1"]')).not.toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('shows an image through the attachment of the page, placed by its offset', () => {
    const { container } = show(IMAGE, false)
    const image = container.querySelector('img')!
    expect(image).toHaveAttribute('src', '/api/v1/attachments/a1/content')
    expect(image.style.objectPosition).toBe('50% 30%')
  })

  it('moves the image with the arrow keys and saves where it ended', async () => {
    const user = userEvent.setup()
    show(IMAGE, true)
    await user.click(screen.getByRole('button', { name: 'Reposition' }))
    const slider = screen.getByRole('slider')
    expect(slider).toHaveAttribute('aria-valuenow', '30')
    await user.keyboard('{ArrowDown}{ArrowDown}')
    expect(slider).toHaveAttribute('aria-valuenow', '40')
    await user.click(screen.getByRole('button', { name: 'Save position' }))
    expect(update).toHaveBeenCalledWith(
      { pageId: 'p1', cover: { offset: 40 } },
      expect.objectContaining({ onError: expect.any(Function) }),
    )
  })

  it('puts the image back where it was when the move is cancelled, and stays between the edges', async () => {
    const user = userEvent.setup()
    show({ ...IMAGE, offset: 98 }, true)
    await user.click(screen.getByRole('button', { name: 'Reposition' }))
    await user.keyboard('{ArrowDown}{ArrowDown}')
    expect(screen.getByRole('slider')).toHaveAttribute('aria-valuenow', '100')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('slider')).toBeNull()
    expect(update).not.toHaveBeenCalled()
  })

  it('removes the cover and offers the colours and the upload in its picker', async () => {
    const user = userEvent.setup()
    show(IMAGE, true, true)
    await user.click(screen.getByRole('button', { name: 'Slate' }))
    expect(update).toHaveBeenLastCalledWith(
      { pageId: 'p1', cover: { token: 'slate' } },
      expect.objectContaining({ onError: expect.any(Function) }),
    )
    expect(screen.getByRole('button', { name: 'Upload an image' })).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Remove cover' })[0]!)
    expect(update).toHaveBeenLastCalledWith(
      { pageId: 'p1', cover: null },
      expect.objectContaining({ onError: expect.any(Function) }),
    )
  })

  it('refuses a file that is not a PNG, JPEG, GIF or WebP image', async () => {
    const user = userEvent.setup({ applyAccept: false })
    show(IMAGE, true, true)
    const input = document.querySelector('input[type="file"]')!
    await user.upload(
      input as HTMLInputElement,
      new File(['x'], 'a.svg', { type: 'image/svg+xml' }),
    )
    expect(upload).not.toHaveBeenCalled()
    await user.upload(input as HTMLInputElement, new File(['x'], 'a.webp', { type: 'image/webp' }))
    expect(upload).toHaveBeenCalledTimes(1)
  })
})
