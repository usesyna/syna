import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { CalendarSection } from './CalendarSection'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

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
    return Response.json({ active, url })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function visit() {
    return render(
      <QueryClientProvider client={client}>
        <CalendarSection />
      </QueryClientProvider>,
    )
  }
  const page = visit()
  await user.click(await screen.findByRole('button', { name: 'Create calendar link' }))
  const field = await screen.findByRole('textbox', { name: 'Private calendar URL' })
  expect(field).toHaveValue('https://syna.example/calendar/1')
  await user.click(screen.getByRole('button', { name: 'Copy link' }))
  expect(await navigator.clipboard.readText()).toBe('https://syna.example/calendar/1')
  page.unmount()
  visit()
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

  await user.click(screen.getByRole('button', { name: 'Revoke link' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Revoke link' }))
  expect(await screen.findByRole('button', { name: 'Create calendar link' })).toBeVisible()
  expect(screen.queryByRole('textbox')).toBeNull()
})
