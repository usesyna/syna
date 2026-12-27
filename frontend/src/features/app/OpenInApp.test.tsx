import { act, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { OpenInApp } from './OpenInApp'

type Moved = (state: { location: URL }) => void
const { page } = vi.hoisted(() => ({
  page: { url: '', phone: true, listeners: new Set<unknown>() },
}))
vi.mock('@/app/router', () => ({
  router: {
    get state() {
      return { location: new URL(page.url, 'https://syna.example.com') }
    },
    subscribe: (then: Moved) => {
      page.listeners.add(then)
      return () => page.listeners.delete(then)
    },
  },
}))
vi.mock('@/api/hooks', () => ({ useInstance: () => ({ data: { app_contract: 1 } }) }))
vi.mock('@/lib/useMediaQuery', () => ({ useMediaQuery: () => page.phone }))

const go = (url: string) =>
  act(() => {
    page.url = url
    const location = new URL(url, 'https://syna.example.com')
    for (const then of [...page.listeners] as Moved[]) then({ location })
  })
const target = () =>
  new URL(screen.getByRole<HTMLAnchorElement>('link').href).searchParams.get('url')

beforeEach(() => {
  localStorage.clear()
  page.url = '/w/acme/tasks?in=one'
  page.phone = true
})

it('opens the place the page is at now', () => {
  render(<OpenInApp />)
  expect(target()).toMatch(/\/w\/acme\/tasks\?in=one$/)
  go('/w/acme/tasks?in=two#last')
  expect(target()).toMatch(/\/w\/acme\/tasks\?in=two#last$/)
})

it('opens the place the page moved to before the offer was shown', () => {
  page.phone = false
  const { rerender } = render(<OpenInApp />)
  go('/w/acme/tasks?in=two')
  page.phone = true
  rerender(<OpenInApp />)
  expect(target()).toMatch(/\/w\/acme\/tasks\?in=two$/)
})

it('goes away at the next page', () => {
  render(<OpenInApp />)
  go('/w/acme')
  expect(screen.queryByRole('link')).toBeNull()
})

it.each([
  '/messages',
  '/messages/one?thread=two',
  '/w/acme/c/one',
  '/w/acme/c/threads',
  '/w/acme/ask',
])('does not cover what one writes in: %s', (url) => {
  page.url = url
  render(<OpenInApp />)
  expect(screen.queryByRole('link')).toBeNull()
})

it('goes away when the sign-in leads to a conversation', () => {
  page.url = '/login?next=%2Fmessages%2Fone'
  render(<OpenInApp />)
  expect(target()).toMatch(/\/messages\/one$/)
  go('/messages/one')
  expect(screen.queryByRole('link')).toBeNull()
})
