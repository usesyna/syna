import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// The first minutes of an instance: what Syna is, the sample company, setup, and calm notices.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let problems: string[]
let personal: string

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  await signInAdmin(context.request)
  const me = await (await context.request.get('/api/v1/auth/me')).json()
  personal = me.workspaces.find((item: { kind: string }) => item.kind === 'personal').slug
  await createWorkspace(context.request, 'First Run', 'first-run')
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context.close()
})

test('a fresh workspace says what Syna is and offers three ways to begin', async () => {
  await page.goto('/w/first-run')
  await expect(page.getByRole('heading', { name: 'Welcome, Ada', level: 1 })).toBeVisible()
  await expect(
    page.getByText("Syna is where your company's knowledge lives", { exact: false }),
  ).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Explore a sample company' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Connect a first source' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Write a first page' })).toBeVisible()

  // The checklist reflects what the instance really has: no model provider yet, nobody invited.
  const checklist = page.getByRole('region', { name: 'Set up Syna' })
  await expect(checklist.getByRole('heading', { name: 'Add a model provider' })).toBeVisible()
  await expect(checklist.getByRole('heading', { name: 'Invite your team' })).toBeVisible()
  await expect(checklist.getByRole('link', { name: 'Choose a provider' })).toHaveAttribute(
    'href',
    '/w/first-run/settings/models',
  )
})

test('the checklist stays away once it is hidden', async () => {
  await page.getByRole('button', { name: 'Hide', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Set up Syna' })).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Explore a sample company' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Set up Syna' })).toHaveCount(0)
})

test('loading the sample company lands in a workspace with pages', async () => {
  await page.goto(`/w/${personal}`)
  await page.getByRole('button', { name: 'Load the sample company' }).click()
  await expect(page).not.toHaveURL(new RegExp(`/w/${personal}$`), { timeout: 60_000 })

  const banner = page.getByRole('region', { name: 'This is a sample workspace' })
  await expect(banner).toBeVisible()
  await expect(page.getByRole('button', { name: 'Customer support' })).toBeVisible()
  const pages = await (await context.request.get('/api/v1/auth/me')).json()
  expect(pages.workspaces.some((item: { is_sample: boolean }) => item.is_sample)).toBe(true)

  // Who is in it: names and roles, nothing that lets anyone sign in.
  await banner.getByRole('button', { name: 'Who is here' }).click()
  const people = page.getByRole('dialog', { name: 'People in this sample' })
  await expect(people.getByText('Ada Lovelace')).toBeVisible()
  await expect(people.getByText('Owner', { exact: true })).toBeVisible()
  await expect(people.getByText(/password/i)).toHaveCount(0)
  await people.getByRole('button', { name: 'Close' }).first().click()
})

test('removing the sample says what goes, and takes it away', async () => {
  const banner = page.getByRole('region', { name: 'This is a sample workspace' })
  await banner.getByRole('button', { name: 'Remove it' }).click()
  const dialog = page.getByRole('dialog', { name: 'Remove the sample workspace?' })
  await expect(dialog).toContainText('deletes the whole sample workspace for good')
  await expect(dialog).toContainText('Nothing outside the sample is touched')

  // Content is still settling in the background for a moment after loading: try again if refused.
  await expect(async () => {
    await dialog.getByRole('button', { name: 'Remove the sample' }).click()
    await expect(page).toHaveURL(new RegExp(`/w/${personal}$`), { timeout: 4000 })
  }).toPass({ timeout: 30_000 })

  await expect(page.getByRole('heading', { name: 'Explore a sample company' })).toBeVisible()
  const status = await (await context.request.get('/api/v1/sample-workspace')).json()
  expect(status).toMatchObject({ sample: null, offered: true })
})

test('a screen that needs a model says so once, calmly', async () => {
  await page.goto(`/w/${personal}/ask`)
  const note = page.getByRole('note')
  await expect(note).toContainText('Ask Syna needs a model provider')
  await expect(note.getByRole('link', { name: 'Choose a model provider' })).toBeVisible()
  await note.getByRole('button', { name: 'Hide this notice' }).click()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Ask Syna', level: 1 })).toBeVisible()
  await expect(page.getByRole('note')).toHaveCount(0)
})

test('inviting people says when the instance cannot send email', async () => {
  await page.goto('/w/first-run/people')
  await page.getByRole('button', { name: 'Invite people' }).first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('note')).toContainText("can't send email yet")
})
