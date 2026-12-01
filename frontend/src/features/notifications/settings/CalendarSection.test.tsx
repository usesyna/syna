import { QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { createQueryClient } from '@/app/providers'
import i18n from '@/i18n'
import { CalendarSection } from './CalendarSection'

afterEach(async () => {
  cleanup()
  vi.unstubAllGlobals()
  await i18n.changeLanguage('en')
})

function visit(client = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <CalendarSection />
    </QueryClientProvider>,
  )
}

it('copies a newly issued URL and confirms regeneration and revocation', async () => {
  const user = userEvent.setup()
  let issued = 0
  let active = false
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname
    let url = null
    if (request.method === 'POST' && path.startsWith('/api/v1/me/calendar')) {
      active = true
      url = 'https://syna.example/calendar/' + ++issued
    } else if (request.method === 'DELETE') {
      active = false
    }
    return Response.json({ active, url, generation: active ? String(issued) : null })
  })
  const client = createQueryClient()
  const page = visit(client)
  await user.click(await screen.findByRole('button', { name: 'Create calendar link' }))
  const field = await screen.findByRole('textbox', { name: 'Private calendar URL' })
  expect(field).toHaveValue('https://syna.example/calendar/1')
  await user.click(screen.getByRole('button', { name: 'Copy link' }))
  expect(await navigator.clipboard.readText()).toBe('https://syna.example/calendar/1')
  page.unmount()
  visit(client)
  expect(await screen.findByText(/Your calendar link is active/)).toBeVisible()
  expect(screen.queryByRole('textbox')).toBeNull()

  await user.click(screen.getByRole('button', { name: 'Regenerate link' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
  expect(issued).toBe(1)
  await user.click(screen.getByRole('button', { name: 'Regenerate link' }))
  await user.click(
    within(screen.getByRole('dialog')).getByRole('button', { name: 'Regenerate link' }),
  )
  expect(await screen.findByRole('textbox')).toHaveValue('https://syna.example/calendar/2')

  // Another tab regenerates the link while this section stays mounted.
  await waitFor(() => expect(client.isFetching()).toBe(0))
  issued++
  fireEvent(document, new Event('visibilitychange', { bubbles: true }))
  expect(await screen.findByText(/Your calendar link is active/)).toBeVisible()
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Copy link' })).toBeNull()

  await user.click(screen.getByRole('button', { name: 'Revoke link' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Revoke link' }))
  expect(await screen.findByRole('button', { name: 'Create calendar link' })).toBeVisible()
  expect(screen.queryByRole('textbox')).toBeNull()
})

it.each([
  [
    'en',
    'Create calendar link',
    'A calendar link already exists. Regenerate it if you need a new copy.',
  ],
  [
    'it',
    'Crea link al calendario',
    'Esiste già un link al calendario. Rigeneralo se ti serve una nuova copia.',
  ],
])('shows the concurrent creation error in %s', async (language, createLabel, message) => {
  await i18n.changeLanguage(language)
  const user = userEvent.setup()
  let generation: string | null = null
  vi.stubGlobal('fetch', async (request: Request) => {
    if (request.method === 'POST') {
      generation = '1'
      return Response.json(
        { code: 'calendar.already_active', detail: 'Calendar link already exists' },
        { status: 409 },
      )
    }
    return Response.json({ active: generation !== null, url: null, generation })
  })
  visit()
  await user.click(await screen.findByRole('button', { name: createLabel }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
})
