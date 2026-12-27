import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { answered, away, readKept, useReadOnly } from '@/lib/offline'
import { OfflineLine } from './OfflineLine'

const PAGE = '0b6f1a52-8d0f-4c1e-9a77-1f0a5b8c2d3e'
const hours = (count: number) => Date.now() - count * 3_600_000
const read = vi.fn()
const left = () => Promise.resolve()
const challenge = () => Promise.resolve()

beforeEach(async () => {
  await i18n.changeLanguage('en')
  Object.assign(window, { Capacitor: { Plugins: { Offline: { read, left, challenge } } } })
})
afterEach(() => {
  act(answered)
  Reflect.deleteProperty(window, 'Capacitor')
})

function show(path: string) {
  function Closed() {
    return <p>{useReadOnly() ? 'closed' : 'open'}</p>
  }
  render(
    <MemoryRouter initialEntries={[path]}>
      <OfflineLine />
      <Closed />
      <input aria-label="cell" />
    </MemoryRouter>,
  )
}

it('says why the server is away and how old the page on screen is', async () => {
  show(`/w/acme/p/one/${PAGE}`)
  expect(screen.queryByRole('status')).toBeNull()
  act(() => away('server'))
  expect(screen.getByRole('status')).toHaveTextContent(
    'The server does not answer. What you see is from moments ago.',
  )
  read.mockResolvedValueOnce({ body: '{}', at: hours(3) })
  read.mockResolvedValueOnce({ body: '{}', at: hours(9) })
  await act(async () => {
    await readKept(`GET /api/v1/pages/${PAGE}`)
    await readKept('GET /api/v1/me/home')
  })
  act(() => away('offline'))
  expect(screen.getByRole('status')).toHaveTextContent('You are offline.')
  expect(screen.getByRole('status')).toHaveTextContent('is from 3 hours ago')
  act(answered)
  expect(screen.queryByRole('status')).toBeNull()
})

it('closes databases once the field being written is left', async () => {
  show('/')
  screen.getByLabelText('cell').focus()
  act(() => away('offline'))
  expect(screen.getByText('open')).toBeVisible()
  await act(async () => {
    screen.getByLabelText('cell').blur()
    await new Promise((resolve) => setTimeout(resolve, 5))
  })
  expect(screen.getByText('closed')).toBeVisible()
})
