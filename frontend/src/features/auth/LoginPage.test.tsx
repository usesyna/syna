import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { LoginPage } from './LoginPage'

const asked: URL[] = []

function answer(path: string): [number, unknown] {
  if (path.endsWith('/auth/me')) return [401, { code: 'auth.not_authenticated' }]
  if (path.endsWith('/instance')) return [200, { capabilities: [], auth_providers: [] }]
  if (path.endsWith('/auth/login'))
    return [401, { code: 'auth.two_step_required', params: { challenge: 'x' } }]
  return [200, {}]
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  asked.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation((input) => {
      const url = new URL((input as Request).url)
      asked.push(url)
      const [status, body] = answer(url.pathname)
      return Promise.resolve(Response.json(body, { status }))
    }),
  )
})
afterEach(() => vi.unstubAllGlobals())

it('says at every step for which app the person signs in', async () => {
  const challenge = 'c'.repeat(43)
  const next = `/app/authorize?challenge=${challenge}&state=${'s'.repeat(43)}&name=iPhone&platform=ios`
  const router = createMemoryRouter([{ path: '*', element: <LoginPage /> }], {
    initialEntries: [`/login?next=${encodeURIComponent(next)}`],
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ThemeProvider>
        <RouterProvider router={router} />
      </ThemeProvider>
    </QueryClientProvider>,
  )
  await userEvent.type(await screen.findByLabelText(i18n.t('auth:email')), 'anna@example.com')
  await userEvent.type(screen.getByLabelText(i18n.t('auth:password')), 'secret{Enter}')
  await screen.findByRole('heading', { name: i18n.t('auth:twoStep.title') })
  await userEvent.keyboard('123456')
  const steps = () => asked.filter((url) => url.pathname.includes('/auth/login'))
  await waitFor(() => expect(steps()).toHaveLength(2))
  expect(steps().map((url) => url.searchParams.get('for_app'))).toEqual([challenge, challenge])
})
