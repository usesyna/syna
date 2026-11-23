import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect } from 'react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { SiteWhiteboard } from './SiteWhiteboard'

const { api, state } = vi.hoisted(() => {
  const state = {
    isLoading: false,
    width: 800,
    height: 600,
    offsetLeft: 20,
    offsetTop: 40,
    scrollX: 0,
    scrollY: 0,
    zoom: { value: 1 },
  }
  const api = {
    getAppState: () => state,
    scrollToContent: vi.fn(),
    updateScene: vi.fn(),
  }
  return { api, state }
})

vi.mock('@excalidraw/excalidraw', () => ({
  Excalidraw: ({
    excalidrawAPI,
    onChange,
    viewModeEnabled,
    theme,
  }: {
    excalidrawAPI: (value: typeof api) => void
    onChange: (elements: unknown[], appState: typeof state) => void
    viewModeEnabled: boolean
    theme: string
  }) => {
    useEffect(() => {
      excalidrawAPI(api)
      onChange([], state)
    }, [excalidrawAPI, onChange])
    return <canvas data-view-mode={viewModeEnabled} data-canvas-theme={theme} />
  },
}))

it('opens a themed read-only viewer with zoom controls, traps focus and restores it on close', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  render(
    <MemoryRouter>
      <button>Before board</button>
      <SiteWhiteboard theme="dark" scene={[]} href={() => null} label={() => null} />
      <button>After board</button>
    </MemoryRouter>,
  )

  const open = screen.getByRole('button', { name: 'Open full screen' })
  await user.click(open)
  const fullscreen = screen.getByRole('dialog', { name: 'Read-only whiteboard' })
  const viewer = within(fullscreen)
  const canvas = fullscreen.querySelector('canvas')!
  expect(fullscreen).toHaveClass('fixed', 'inset-0', 'h-dvh')
  expect(fullscreen).toHaveAttribute('data-theme', 'dark')
  expect(canvas).toHaveAttribute('data-view-mode', 'true')
  expect(canvas).toHaveAttribute('data-canvas-theme', 'dark')
  expect(api.scrollToContent).toHaveBeenLastCalledWith(
    undefined,
    expect.objectContaining({ fitToViewport: true }),
  )
  const close = viewer.getByRole('button', { name: 'Close full screen' })
  const fit = viewer.getByRole('button', { name: 'Fit to screen' })
  expect(close).toHaveFocus()
  await user.tab({ shift: true })
  expect(fit).toHaveFocus()
  await user.tab()
  expect(close).toHaveFocus()

  await user.click(viewer.getByRole('button', { name: 'Zoom in' }))
  expect(api.updateScene).toHaveBeenLastCalledWith({
    appState: expect.objectContaining({ zoom: { value: 1.25 } }),
  })
  await user.click(viewer.getByRole('button', { name: 'Zoom out' }))
  expect(api.updateScene).toHaveBeenLastCalledWith({
    appState: expect.objectContaining({ zoom: { value: 0.8 } }),
  })
  const canvasWheel = vi.fn()
  canvas.addEventListener('wheel', canvasWheel)
  fireEvent.wheel(canvas, { deltaX: 25, deltaY: -100 })
  expect(canvasWheel).toHaveBeenCalledWith(expect.objectContaining({ deltaX: 25, deltaY: -100 }))
  expect(api.updateScene).toHaveBeenCalledTimes(2)

  for (const modifier of [{ ctrlKey: true }, { metaKey: true }]) {
    fireEvent.wheel(canvas, { ...modifier, deltaY: -100, clientX: 220, clientY: 140 })
    const value = Math.exp(0.2)
    expect(api.updateScene).toHaveBeenLastCalledWith({
      appState: {
        zoom: { value },
        scrollX: expect.closeTo(200 / value - 200),
        scrollY: expect.closeTo(100 / value - 100),
      },
    })
  }
  expect(canvasWheel).toHaveBeenCalledTimes(1)
  const fits = api.scrollToContent.mock.calls.length
  await user.click(fit)
  expect(api.scrollToContent).toHaveBeenCalledTimes(fits + 1)

  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(open).toHaveFocus()
  await user.keyboard('{Enter}')
  await user.click(screen.getByRole('button', { name: 'Close full screen' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(open).toHaveFocus()
})
