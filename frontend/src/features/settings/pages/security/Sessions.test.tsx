import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { SettingsPage } from '../../lines/SettingsPage'
import { showPage } from '../testPage'
import { Sessions } from './Sessions'

const session = (id: string, more: object = {}) => ({
  id,
  current: false,
  method: 'password',
  created_at: '2026-12-20T10:00:00Z',
  expires_at: '2027-01-20T10:00:00Z',
  app: null,
  ...more,
})

const Page = () => (
  <SettingsPage page="you.security">
    <Sessions />
  </SettingsPage>
)

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('names a device with the app and signs it out', async () => {
  const app = { name: 'Anna phone', platform: 'ios', last_seen_at: '2026-12-26T10:00:00Z' }
  const { sent } = showPage(Page, {
    'GET auth/sessions': [session('s1', { current: true }), session('s2', { app })],
  })
  expect(await screen.findByText('Anna phone')).toBeInTheDocument()
  expect(screen.getByText(/^iPhone, last used/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Sign Anna phone out' }))
  await waitFor(() => expect(sent[0]).toMatchObject({ method: 'DELETE', path: 'auth/sessions/s2' }))
})

it('says which one is this next to its name, not above the button', async () => {
  showPage(Page, { 'GET auth/sessions': [session('s1', { current: true })] })
  const here = await screen.findByText(i18n.t('settings:youSecurity.sessions.here'))
  expect(here.parentElement).toHaveTextContent(
    i18n.t('settings:youSecurity.sessions.this') as string,
  )
  expect(here.parentElement?.querySelector('button')).toBeNull()
})
