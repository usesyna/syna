import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'
import type { Person } from './support'

// An owner starts the check of who has access, and who looks after a group answers for it.
test.describe.configure({ mode: 'serial' })

const sara: Person = { name: 'Sara Conti', email: 'sara@example.com', password: 'looking-after-1' }
const ugo: Person = { name: 'Ugo Ferri', email: 'ugo@example.com', password: 'being-looked-1' }
const rosa: Person = { name: 'Rosa Bruni', email: 'rosa@example.com', password: 'being-looked-2' }

let owner: BrowserContext
let responsible: BrowserContext
let workspaceId: string

/** With SYNA_E2E_SHOTS, pictures of what is shown at each width, to look at. */
async function shots(page: Page, name: string) {
  if (!process.env.SYNA_E2E_SHOTS) return
  for (const [width, scheme] of [
    [1920, 'light'],
    [1280, 'dark'],
    [390, 'light'],
    [390, 'dark'],
  ] as const) {
    await page.setViewportSize({ width, height: 1000 })
    await page.emulateMedia({ colorScheme: scheme })
    await page.waitForTimeout(400)
    await page.screenshot({
      path: `${process.env.SYNA_E2E_SHOTS}/${name}-${width}-${scheme}.png`,
    })
  }
  await page.setViewportSize({ width: 1280, height: 900 })
}

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  await signInAdmin(owner.request)
  const workspace = await createWorkspace(owner.request, 'Acme', 'acme')
  workspaceId = workspace.id
  for (const person of [sara, ugo, rosa])
    await addMember(owner.request, browser, workspace.id, person, 'editor')
  const members = await (
    await owner.request.get(`/api/v1/workspaces/${workspace.id}/members`)
  ).json()
  const idOf = (person: Person) =>
    members.find((member: { email: string }) => member.email === person.email).user_id
  const project = await owner.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Prices', visibility: 'private', default_level_rank: 0 },
  })
  await owner.request.post(`/api/v1/projects/${(await project.json()).id}/members`, {
    data: { user_id: idOf(rosa), role: 'viewer' },
  })
  const groups = `/api/v1/workspaces/${workspace.id}/groups`
  const made = await owner.request.post(groups, { data: { name: 'Design', user_ids: [] } })
  expect(made.ok()).toBe(true)
  const { id, revision } = await made.json()
  const saved = await owner.request.put(`${groups}/${id}`, {
    data: {
      name: 'Design',
      revision,
      people: [
        { user_id: idOf(sara), is_responsible: true },
        { user_id: idOf(ugo) },
        { user_id: idOf(rosa) },
      ],
    },
  })
  expect(saved.ok()).toBe(true)
  responsible = await signedIn(browser, sara)
})

test.afterAll(async () => {
  await owner?.close()
  await responsible?.close()
})

test('an owner turns it on and starts one', async ({ browser }) => {
  const page = await owner.newPage()
  await page.goto('/settings/w/acme/people?open=ws.accessReview')
  await expect(page.getByText('Never, unless you start one')).toBeVisible()
  await page.getByRole('radio', { name: 'Every 6 months' }).click()
  await expect(page.getByText(/The next one starts on/)).toBeVisible()
  await page.getByRole('button', { name: 'Start one now' }).click()
  await expect(page.getByText(/One is open: 0 of 5 answered/)).toBeVisible()
  await shots(page, 'b-line')
  await page.getByRole('link', { name: 'Open the lists' }).click()
  await expect(page.getByRole('heading', { name: 'Who keeps their access' })).toBeVisible()
  await expect(page.getByText('Waiting for Sara Conti')).toBeVisible()
  await shots(page, 'b-owner')
  await page.close()
  if (process.env.SYNA_E2E_SHOTS) {
    const italian = await browser.newContext({
      locale: 'it-IT',
      storageState: { cookies: (await owner.storageState()).cookies, origins: [] },
    })
    const other = await italian.newPage()
    await other.goto('/settings/w/acme/people?open=ws.accessReview')
    await expect(other.getByText('Ogni 6 mesi').first()).toBeVisible()
    await shots(other, 'b-line-it')
    await other.goto('/w/acme/access-review')
    await expect(other.getByRole('heading', { name: 'Chi mantiene l’accesso' })).toBeVisible()
    await shots(other, 'b-owner-it')
    await italian.close()
  }
})

test('who looks after the group keeps one person and removes another', async () => {
  const page = await responsible.newPage()
  await page.goto('/w/acme/inbox')
  await page
    .getByText(/Check who should keep their access/)
    .first()
    .click()
  await shots(page, 'b-inbox')
  await page.goto('/w/acme/access-review')
  await expect(page.getByRole('button', { name: /The group Design/ })).toBeVisible()
  await expect(page.getByText('Prices')).toHaveCount(0)
  await shots(page, 'b-list')
  await page.getByRole('button', { name: 'Keep Ugo Ferri' }).click()
  await expect(page.getByText('Stays, says Sara Conti')).toBeVisible()
  await page.getByRole('button', { name: 'Remove Rosa Bruni' }).click()
  await expect(page.getByRole('dialog')).toContainText('leaves the group Design')
  await shots(page, 'b-ask')
  await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('Removed by Sara Conti')).toBeVisible()
  await shots(page, 'b-done')
  await page.close()

  const groups = await (await owner.request.get(`/api/v1/workspaces/${workspaceId}/groups`)).json()
  const names = groups[0].people.map((person: { name: string }) => person.name)
  expect(names.sort()).toEqual(['Sara Conti', 'Ugo Ferri'])
})

test('the outcome is downloaded', async () => {
  const page = await owner.newPage()
  await page.goto('/settings/w/acme/people?open=ws.accessReview')
  const waiting = page.waitForEvent('download')
  await page.getByRole('link', { name: /Download the review/ }).click()
  const text = await readFile(await (await waiting).path(), 'utf8')
  expect(text).toContain('Design,Rosa Bruni,rosa@example.com,no,In the group,,Removed,Sara Conti')
  await page.close()
})
