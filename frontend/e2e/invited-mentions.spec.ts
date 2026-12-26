import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

// Somebody named before they join, told in order: the mentions in a page, in a comment and in
// a channel, what the others read, and what the person finds at their first entry.
test.describe.configure({ mode: 'serial' })

const SLUG = 'invited-mentions'
const luca = {
  name: 'Luca Ferri',
  email: 'luca.mentioned@example.com',
  password: 'before-the-first-day-1',
}
const grace = {
  name: 'Grace Hopper',
  email: 'grace.mentions@example.com',
  password: 'correct horse battery staple',
}

const DESK = {
  viewport: { width: 1280, height: 800 },
  colorScheme: process.env.LOOK === 'dark' ? ('dark' as const) : ('light' as const),
}

let owner: BrowserContext
let reader: BrowserContext
let person: BrowserContext
let page: Page
let link: string
let pageUrl: string
let channelUrl: string
const lines: string[][] = []

// With SHOTS=<folder> and LOOK=light or dark, pictures of the screens on a desk and a phone.
async function shoot(target: Page, name: string) {
  if (!process.env.SHOTS) return
  const size = target.viewportSize()!
  for (const width of [1280, 390]) {
    await target.setViewportSize({ width, height: width === 390 ? 844 : 800 })
    await target.waitForTimeout(400)
    await target.screenshot({
      path: `${process.env.SHOTS}/${name}-${process.env.LOOK}-${width}.png`,
    })
  }
  await target.setViewportSize(size)
}

/** Picks who is invited after "@", in whatever is being written. */
async function pickInvited(name: string) {
  const option = page.getByRole('option', { name: new RegExp(luca.email) })
  await page.keyboard.type('@luca.men')
  await expect(option).toContainText('Pending')
  if (process.env.SHOTS) {
    await page.screenshot({ path: `${process.env.SHOTS}/${name}-${process.env.LOOK}.png` })
  }
  await option.click()
  await expect(option).toHaveCount(0)
}

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext(DESK)
  page = await owner.newPage()
  lines.push(watchConsole(page))
  const { request } = owner
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Invited Mentions', SLUG)
  await addMember(request, browser, workspace.id, grace)
  const [project] = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const plan = await (
    await request.post(`/api/v1/projects/${project.id}/pages`, { data: { title: 'Launch plan' } })
  ).json()
  pageUrl = `/w/${SLUG}/p/${project.slug}/pages/${plan.id}`
  const channel = await (
    await request.post(`/api/v1/projects/${project.id}/channels`, { data: { name: 'launch' } })
  ).json()
  channelUrl = `/w/${SLUG}/c/${channel.id}`
  const invited = await request.post(`/api/v1/workspaces/${workspace.id}/invites`, {
    data: { email: luca.email, role: 'editor', clearance_rank: 10, projects: [] },
  })
  link = (await invited.json()).link
})

test.afterAll(async () => {
  await owner.close()
  await reader?.close()
  await person?.close()
})

test('somebody invited is mentioned in a page, a comment and a channel', async () => {
  await page.goto(pageUrl)
  const text = page.locator('.bn-editor')
  await expect(text).toHaveAttribute('contenteditable', 'true')
  await text.click()
  await page.keyboard.type('The press kit goes to ')
  await pickInvited('page-menu')
  await expect(text.getByText(`@${luca.email}`)).toContainText('Pending')

  await text.getByText('The press kit').dblclick({ position: { x: 12, y: 8 } })
  await expect(page.getByRole('button', { name: 'Comment on the selection' })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+Shift+m')
  await expect(page.getByRole('textbox', { name: 'New comment' })).toBeFocused()
  await pickInvited('comment-menu')
  await page.keyboard.type('can you check it?')
  await page.keyboard.press('Enter')
  await expect(page.getByText('can you check it?')).toBeVisible()
  await expect(page.getByText(`@${luca.email}`)).toHaveCount(2)
  await shoot(page, 'page')

  await page.goto(channelUrl)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('textbox', { name: /^Message #launch/ }).click()
  await pickInvited('channel-menu-390')
  await page.keyboard.type('starts on Monday')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('log').getByText(`@${luca.email}`)).toContainText('Pending')
  await page.setViewportSize({ width: 1280, height: 800 })
  await shoot(page, 'channel')
})

test('the others read that somebody is invited, not who', async ({ browser }) => {
  reader = await signedIn(browser, grace)
  const theirs = await reader.newPage()
  lines.push(watchConsole(theirs))
  await theirs.goto(channelUrl)
  await expect(theirs.getByRole('log').getByText('@Invited person')).toBeVisible()
  await shoot(theirs, 'others-channel')
  await theirs.getByRole('button', { name: 'Join', exact: true }).click()
  await theirs.getByRole('textbox', { name: /^Message #launch/ }).click()
  await theirs.keyboard.type('@luca')
  await expect(theirs.getByRole('option', { name: /luca/ })).toHaveCount(0)
  await theirs.goto(pageUrl)
  await expect(theirs.locator('.bn-editor').getByText('@Invited person')).toBeVisible()
  await expect(theirs.locator('body')).not.toContainText(luca.email)
})

test('at the first entry they hear of it once and open it', async ({ browser }) => {
  person = await browser.newContext(DESK)
  const theirs = await person.newPage()
  lines.push(watchConsole(theirs))
  await theirs.goto(link)
  await theirs.getByRole('textbox', { name: 'Your name' }).fill(luca.name)
  await theirs.getByLabel('Choose a password', { exact: true }).fill(luca.password)
  await theirs.getByRole('button', { name: 'Create account and join' }).click()
  await expect(theirs).toHaveURL(new RegExp(`/w/${SLUG}$`))

  await theirs.goto(`/w/${SLUG}/notifications`)
  const told = theirs.getByRole('link', {
    name: /You were mentioned in \d places? before you joined/,
  })
  await expect(told).toHaveCount(1)
  await expect(theirs.getByRole('link', { name: 'Comment on Launch plan' })).toBeVisible()
  await shoot(theirs, 'notification')
  await theirs.getByRole('link', { name: 'launch', exact: true }).last().click()
  await expect(theirs).toHaveURL(new RegExp(`/w/${SLUG}/c/`))
  await expect(theirs.getByRole('log').getByText(`@${luca.name}`)).toBeVisible()
  await shoot(theirs, 'opened')

  // Who had the page open or comes back reads the name.
  await page.goto(pageUrl)
  await expect(page.locator('.bn-editor').getByText(`@${luca.name}`)).toBeVisible()
  await expect(page.locator('body')).not.toContainText(luca.email)
})

test('nothing unexpected was logged', () => {
  expect(lines.flat()).toEqual([])
})
