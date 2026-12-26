import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import {
  addMember,
  createWorkspace,
  openLine,
  signedIn,
  signInAdmin,
  watchConsole,
} from './support'

// Who knows about something, told in order: an owner turns it on after the notice, a colleague
// says what to ask them about, somebody asks, and the colleague leaves. No model is set up.
test.describe.configure({ mode: 'serial', timeout: 90_000 })

const SLUG = 'who-knows'
const SHOTS = process.env.SHOTS
const paola = {
  name: 'Paola Neri',
  email: 'paola.neri@example.com',
  password: 'customs-and-duty-1',
}
const QUESTION = 'Who knows about customs?'

let owner: BrowserContext
let person: BrowserContext
let page: Page
let theirs: Page
const lines: string[][] = []

/** The page as it is, light and dark, on a computer and on a phone. */
async function shots(target: Page, name: string) {
  if (!SHOTS) return
  for (const colorScheme of ['light', 'dark'] as const) {
    await target.emulateMedia({ colorScheme, reducedMotion: 'reduce' })
    for (const width of [1280, 390]) {
      await target.setViewportSize({ width, height: width === 390 ? 844 : 800 })
      await target.waitForTimeout(400)
      await target.screenshot({ path: `${SHOTS}/${name}-${colorScheme}-${width}.png` })
    }
  }
  await target.emulateMedia({ colorScheme: 'light' })
  await target.setViewportSize({ width: 1280, height: 720 })
}

async function ask(target: Page, question: string) {
  await target.goto(`/w/${SLUG}/ask?workspace=${SLUG}`)
  await target.getByRole('textbox', { name: 'Your question' }).fill(question)
  await target.keyboard.press('Enter')
  await expect(target).toHaveURL(/\/ask\/[0-9a-f-]{36}/)
}

test.beforeAll(async ({ browser }) => {
  owner = await browser.newContext()
  page = await owner.newPage()
  lines.push(watchConsole(page))
  await signInAdmin(owner.request)
  const { id } = await createWorkspace(owner.request, 'Who Knows', SLUG)
  await addMember(owner.request, browser, id, paola)
  person = await signedIn(browser, paola)
  theirs = await person.newPage()
  lines.push(watchConsole(theirs))
  const [general] = (await (
    await owner.request.get(`/api/v1/workspaces/${id}/projects`)
  ).json()) as { id: string }[]
  for (const title of ['Customs clearance', 'Customs duties 2026']) {
    const created = await person.request.post(`/api/v1/projects/${general!.id}/pages`, {
      data: { title },
    })
    expect(created.ok()).toBe(true)
    const content = `/api/v1/pages/${((await created.json()) as { id: string }).id}/content`
    const { version } = (await (await person.request.get(content)).json()) as { version: string }
    const written = await person.request.put(content, {
      data: {
        base_version: version,
        text: 'Customs ask for the declaration of every shipment.',
      },
    })
    expect(written.ok()).toBe(true)
  }
  // Pages enter the memory a few seconds after they are written.
  await expect
    .poll(
      async () => {
        const found = await owner.request.get('/api/v1/search', {
          params: { q: 'customs', workspace_id: id },
        })
        return ((await found.json()) as { hits: unknown[] }).hits?.length ?? 0
      },
      { timeout: 60_000 },
    )
    .toBeGreaterThan(1)
})

test.afterAll(async () => {
  await owner.close()
  await person.close()
})

test('an owner turns it on after reading what it does', async () => {
  await page.goto(`/w/${SLUG}/settings/models`)
  const line = page.getByRole('switch', { name: 'Who knows what' })
  await expect(line).not.toBeChecked()
  await line.click()
  const notice = page.getByRole('dialog')
  await expect(notice).toContainText('Tell everyone before you turn it on')
  await shots(page, 'notice')
  await notice.getByRole('button', { name: 'Turn on' }).click()
  await expect(line).toBeChecked()
  await shots(page, 'setting')
})

test('a colleague says what to ask them about', async () => {
  await theirs.goto('/settings/you/profile')
  const line = await openLine(theirs, 'you.whoKnows')
  await line.getByRole('textbox', { name: 'Ask me about' }).fill('customs and shipments')
  await line.getByRole('button', { name: 'Save' }).click()
  await expect(line).toContainText('Ask me about: customs and shipments')
  await shots(theirs, 'profile')
})

test('asking who knows gives the person and why, and keeps no name', async () => {
  await ask(page, QUESTION)
  const found = page.getByRole('listitem').filter({ hasText: paola.name })
  await expect(found).toContainText('wrote Customs')
  await expect(found).toContainText('customs and shipments')
  await shots(page, 'people')

  await page.reload()
  await expect(page.getByText('The names are not saved')).toBeVisible()
  await expect(page.getByRole('main').getByText(paola.name)).toHaveCount(0)
  await shots(page, 'saved')
  await page.getByRole('button', { name: 'Search again' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: paola.name })).toBeVisible()
})

test('whoever asks not to be suggested is no longer there, and nothing says so', async () => {
  const line = await openLine(theirs, 'you.whoKnows')
  await line.getByRole('radio', { name: /Don’t suggest me/ }).click()
  await expect(line).toContainText('Syna does not suggest you')

  await ask(page, QUESTION)
  await expect(
    page.getByRole('article').getByText('I found nobody in what you can read'),
  ).toBeVisible()
  await expect(page.getByRole('main').getByText(paola.name)).toHaveCount(0)
  await shots(page, 'nobody')
  expect(lines.flat()).toEqual([])
})
