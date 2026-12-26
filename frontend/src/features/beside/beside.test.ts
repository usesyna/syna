import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { canFrame, frameUrl, onScreen } from '@/lib/frame'
import { onHalves } from './actions'
import { clickedBeside, listenForClicks, opensBeside } from './open'
import {
  placeBeside,
  readBeside,
  removeBeside,
  restoreBeside,
  startBeside,
  swapHalves,
} from './store'
import { hasUnsaved, settled } from './unsaved'

const PAGE = '/w/lab/p/launch/pages/1'
let wide = true

beforeEach(() => {
  wide = true
  window.matchMedia = (() => ({ matches: wide })) as unknown as typeof window.matchMedia
})
afterEach(() => {
  removeBeside()
  document.body.replaceChildren()
  vi.useRealTimers()
})

it('opens only what is worth a half, and frames only pages of the app', () => {
  for (const path of [PAGE, '/w/lab/p/launch/whiteboards/2', '/messages/3?message=4'])
    expect(opensBeside(path)).toBe(true)
  for (const path of ['/settings/you/profile', '/w/lab', '/w/lab/p/launch', '/login'])
    expect(opensBeside(path)).toBe(false)
  expect(canFrame('/oauth/consent')).toBe(false)
  expect(canFrame('/login?next=/w/lab')).toBe(false)
  expect(frameUrl('/messages/3?message=4#x')).toBe('/messages/3?message=4&beside=1#x')
})

it('counts nothing as seen in the half beside until it is told that it is shown', async () => {
  expect(onScreen()).toBe(true)
  vi.resetModules()
  vi.stubGlobal('parent', {})
  vi.stubGlobal('name', 'syna-beside')
  const half = await import('@/lib/frame')
  vi.unstubAllGlobals()
  expect(half.framed).toBe(true)
  expect(half.onScreen()).toBe(false)
  half.setOnScreen(true)
  expect(half.onScreen()).toBe(true)
})

it('keeps the halves of a person in the tab, and never those of another one', () => {
  startBeside('ada', PAGE)
  swapHalves()
  placeBeside('/messages/3')
  const kept = sessionStorage.getItem('syna.beside')!
  removeBeside()
  expect(sessionStorage.getItem('syna.beside')).toBeNull()
  sessionStorage.setItem('syna.beside', kept)
  restoreBeside('grace')
  expect(readBeside()).toBeNull()
  restoreBeside('ada')
  expect(readBeside()).toMatchObject({ path: '/messages/3', first: true, run: 0 })
})

it('takes a stored address only when it is a page of the app', () => {
  sessionStorage.setItem(
    'syna.beside',
    JSON.stringify({ userId: 'ada', path: 'https://elsewhere.example/w/lab' }),
  )
  restoreBeside('ada')
  expect(readBeside()).toBeNull()
})

function link(href: string) {
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.addEventListener('click', (event) => event.preventDefault())
  document.body.append(anchor)
  return (init: MouseEventInit) =>
    anchor.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...init }))
}

it('opens a link beside with Alt alone, where two halves fit', () => {
  const stop = listenForClicks('ada')
  const click = link(PAGE)
  click({})
  click({ altKey: true, shiftKey: true })
  click({ metaKey: true })
  expect(readBeside()).toBeNull()
  wide = false
  click({ altKey: true })
  expect(readBeside()).toBeNull()
  expect(clickedBeside()).toBe(false)
  wide = true
  link('https://elsewhere.example' + PAGE)({ altKey: true })
  expect(readBeside()).toBeNull()
  click({ altKey: true })
  expect(readBeside()?.path).toBe(PAGE)
  stop()
})

it('opens in place, never as a download, what has no half of its own', () => {
  const stop = listenForClicks('ada')
  const opened: unknown[] = []
  const off = onHalves((action) => void opened.push(action))
  expect(link('/w/lab/projects')({ altKey: true })).toBe(false)
  expect(opened).toEqual([{ open: '/w/lab/projects' }])
  // A file of the server stays with the browser.
  expect(link('/api/v1/files/1')({ altKey: true })).toBe(true)
  expect(opened).toHaveLength(1)
  off()
  stop()
})

it('waits for what a half is saving, and says when it does not arrive', async () => {
  vi.useFakeTimers()
  const left = vi.fn()
  const warn = (event: Event) => event.preventDefault()
  window.addEventListener('pagehide', left)
  window.addEventListener('beforeunload', warn)
  expect(hasUnsaved(window)).toBe(true)
  const saved = settled(window)
  await vi.advanceTimersByTimeAsync(500)
  window.removeEventListener('beforeunload', warn)
  await vi.advanceTimersByTimeAsync(200)
  expect(await saved).toBe(true)
  expect(left).toHaveBeenCalled()

  window.addEventListener('beforeunload', warn)
  const stuck = settled(window)
  await vi.advanceTimersByTimeAsync(5000)
  expect(await stuck).toBe(false)
  window.removeEventListener('beforeunload', warn)
  window.removeEventListener('pagehide', left)
})
