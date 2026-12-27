import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { showPage } from '@/features/settings/pages/testPage'
import i18n from '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { AuthorizePage } from './AuthorizePage'
import { signsInForApp } from './model'

const request = {
  challenge: 'c'.repeat(43),
  state: 's'.repeat(43),
  name: 'iPhone',
  platform: 'ios' as const,
}
const address = `/app/authorize?${new URLSearchParams(request)}`
const Page = () => (
  <ThemeProvider>
    <AuthorizePage />
  </ThemeProvider>
)
const instance = { app_contract: 1, capabilities: [] }

const refusal = (code: string) =>
  new Response(JSON.stringify({ code, message: code }), {
    status: 403,
    headers: { 'content-type': 'application/json' },
  })

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

it('asks for the second step when it is not recent, then lets the app in', async () => {
  let confirmed = false
  const { sent } = showPage(
    Page,
    {
      'GET instance': instance,
      'POST auth/app/codes': () =>
        confirmed ? { code: 'abc' } : refusal('auth.two_step_confirmation_required'),
      'POST auth/two-step/confirm': () => {
        confirmed = true
        return {}
      },
    },
    address,
  )
  const allow = await screen.findByRole('button', { name: i18n.t('app:authorize.allow') })
  await userEvent.click(allow)
  // Changing one's mind is not a failure.
  await userEvent.click(
    await screen.findByRole('button', { name: i18n.t('account:confirm.cancel') }),
  )
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(screen.queryByRole('alert')).toBeNull()
  await userEvent.click(allow)
  await screen.findByRole('dialog')
  await userEvent.keyboard('123456')
  const open = await screen.findByRole('link', { name: i18n.t('app:authorize.open') })
  expect(open).toHaveAttribute('href', `syna://signed-in?code=abc&state=${request.state}`)
  expect(sent.at(-1)?.body).toMatchObject({ only_for_app: false })
})

it('says when this browser was signed in to only for the app', async () => {
  signsInForApp(request)
  const { sent } = showPage(
    Page,
    { 'GET instance': instance, 'POST auth/app/codes': { code: 'abc' } },
    address,
  )
  await userEvent.click(await screen.findByRole('button', { name: i18n.t('app:authorize.allow') }))
  await waitFor(() => expect(sent[0]?.body).toMatchObject({ only_for_app: true }))
})
