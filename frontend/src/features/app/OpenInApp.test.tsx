import { act, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { OpenInApp } from './OpenInApp'

type Moved = (state: { location: URL }) => void
const { on } = vi.hoisted(() => ({ on: { move: null as Moved | null } }))
vi.mock('@/app/router', () => ({
  router: {
    subscribe: (then: Moved) => {
      on.move = then
      return () => {}
    },
  },
}))
vi.mock('@/api/hooks', () => ({ useInstance: () => ({ data: { app_contract: 1 } }) }))
vi.mock('@/lib/useMediaQuery', () => ({ useMediaQuery: () => true }))

const go = (path: string) =>
  act(() => on.move!({ location: new URL(path, 'https://syna.example.com') }))
const target = () =>
  new URL(screen.getByRole<HTMLAnchorElement>('link').href).searchParams.get('url')

beforeEach(() => {
  localStorage.clear()
  window.history.replaceState(null, '', '/messages?in=one')
})

it('opens the place the page is at now', () => {
  render(<OpenInApp />)
  expect(target()).toMatch(/\/messages\?in=one$/)
  go('/messages?in=two#last')
  expect(target()).toMatch(/\/messages\?in=two#last$/)
})

it('goes away at the next page', () => {
  render(<OpenInApp />)
  go('/w/acme')
  expect(screen.queryByRole('link')).toBeNull()
})
