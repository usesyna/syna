import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { SettingsPage } from '../lines/SettingsPage'
import { WhoKnowsLine as WorkspaceLine } from './ai/WhoKnowsLine'
import { WhoKnowsLine as OwnLine } from './profile/WhoKnowsLine'
import { showPage, workspace } from './testPage'

const Ai = () => (
  <SettingsPage page="ws.models">
    <WorkspaceLine />
  </SettingsPage>
)
const Profile = () => (
  <SettingsPage page="you.profile">
    <p>Profile</p>
    <OwnLine />
  </SettingsPage>
)

const settings = (on: boolean) => ({
  'GET workspaces/w1/settings': { who_knows: on, index_direct_messages: true },
  'PATCH workspaces/w1/settings': { who_knows: !on, index_direct_messages: true },
  'GET workspaces/w1/rules': { who_knows: on, index_direct_messages: true, models: [] },
})
const profile = (on: boolean, choice: object = { suggested: true, ask_about: '' }) => ({
  ...settings(on),
  'GET workspaces/w1/who-knows/me': choice,
  'PUT workspaces/w1/who-knows/me': (body: unknown) => body,
})

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  workspace.role = 'owner'
  vi.unstubAllGlobals()
})

it('an owner turns it on only after a clear notice', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(Ai, settings(false))
  const line = await screen.findByRole('switch', { name: 'Who knows what' })
  await waitFor(() => expect(line).toBeEnabled())
  await user.click(line)
  const notice = await screen.findByRole('dialog')
  expect(notice).toHaveTextContent('Tell everyone before you turn it on')
  expect(sent).toEqual([])
  await user.click(within(notice).getByRole('button', { name: 'Turn on' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ who_knows: true }))
})

it('an admin cannot turn it on, but can turn it off', async () => {
  workspace.role = 'admin'
  const user = userEvent.setup()
  showPage(Ai, settings(false))
  expect(await screen.findByText('Only an owner can turn it on.')).toBeVisible()
  expect(screen.getByRole('switch', { name: 'Who knows what' })).toBeDisabled()
  cleanup()

  const { sent } = showPage(Ai, settings(true))
  const line = await screen.findByRole('switch', { name: 'Who knows what' })
  await waitFor(() => expect(line).toBeChecked())
  await user.click(line)
  await waitFor(() => expect(sent[0]?.body).toEqual({ who_knows: false }))
})

it('a person says what to ask them about, or leaves', async () => {
  workspace.role = 'viewer'
  const user = userEvent.setup()
  const { sent } = showPage(Profile, profile(true))
  await user.click(await screen.findByRole('button', { name: /Who knows what.*can suggest you/ }))
  await user.type(screen.getByRole('textbox', { name: 'Ask me about' }), 'customs')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ suggested: true, ask_about: 'customs' }))
  await user.click(await screen.findByRole('radio', { name: /Don’t suggest me/ }))
  await waitFor(() => expect(sent[1]?.body).toEqual({ suggested: false, ask_about: 'customs' }))
  expect(await screen.findByText('Syna does not suggest you')).toBeVisible()
})

it('is not in the profile where no workspace uses it', async () => {
  showPage(Profile, profile(false))
  expect(await screen.findByText('Profile')).toBeVisible()
  await waitFor(() => expect(fetch).toHaveBeenCalled())
  expect(screen.queryByText('Who knows what')).toBeNull()
})
