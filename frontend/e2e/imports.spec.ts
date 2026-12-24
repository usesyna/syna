import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import { notionExport, obsidianVault } from './documents'
import { goTo } from './palette'
import { attemptSuffix, createWorkspace } from './support'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
let WORKSPACE = 'import-lab'
const RESTRICTED = 20

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page
let projectPath: string
let handbookId: string

const vault = {
  name: 'obsidian-vault.zip',
  mimeType: 'application/zip',
  buffer: obsidianVault(),
}
const notion = {
  name: 'notion-export.zip',
  mimeType: 'application/zip',
  buffer: notionExport(),
}

async function signIn(request: APIRequestContext) {
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: SETUP_TOKEN, name: ada.name, email: ada.email, password: ada.password },
  })
  if (!setup.ok()) {
    const login = await request.post('/api/v1/auth/login', {
      data: { email: ada.email, password: ada.password },
    })
    expect(login.ok()).toBe(true)
  }
}

test.beforeAll(async ({ browser }, testInfo) => {
  WORKSPACE = `import-lab${attemptSuffix(testInfo)}`
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  const workspace = await createWorkspace(context.request, 'Import Lab', WORKSPACE)
  const project = (await (
    await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Atlas', default_level_rank: 10 },
    })
  ).json()) as { id: string; slug: string }
  projectPath = `/w/${WORKSPACE}/p/${project.slug}`
  // A page that is more confidential than the project: what goes inside cannot be less.
  const handbook = (await (
    await context.request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Handbook', kind: 'doc', level_rank: RESTRICTED },
    })
  ).json()) as { id: string }
  handbookId = handbook.id
})

test.afterAll(async () => {
  await context?.close()
})

const dock = () => page.getByRole('region', { name: 'Uploads and imports' })

async function upload(file: typeof vault, source: 'Notion' | 'Obsidian') {
  await page.goto(`${projectPath}/import`)
  await page.getByRole('radio', { name: new RegExp(source) }).click()
  await page.locator('input[type=file]').setInputFiles(file)
  await expect(page.getByRole('heading', { name: 'Review before importing' })).toBeVisible()
}

test('the project page leads to the import, and each source explains how to export', async () => {
  await page.goto(projectPath)
  await page.getByRole('main').getByRole('button', { name: 'New', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Import…', exact: true }).click()
  await expect(page).toHaveURL(/\/import$/)
  await expect(
    page.getByRole('heading', { name: 'Import from Notion or Obsidian', level: 1 }),
  ).toBeVisible()

  await expect(page.getByRole('radio', { name: /Notion/ })).toBeChecked()
  await expect(page.getByText('Pick Markdown & CSV as the format')).toBeVisible()
  await page.getByRole('radio', { name: /Obsidian/ }).click()
  await expect(page.getByText('Zip the whole folder')).toBeVisible()
  await expect(page.getByText('How to export from Obsidian')).toBeVisible()

  // The drop zone is a button: it opens the file picker from the keyboard. The browser
  // reports the picker only once it is told to, which the waiting starts: before the
  // round trips that put the focus on the zone, not right before the key.
  const chooser = page.waitForEvent('filechooser')
  const zone = page.getByRole('button', { name: /Drop the \.zip here/ })
  await zone.focus()
  await expect(zone).toBeFocused()
  await page.keyboard.press('Enter')
  expect((await chooser).isMultiple()).toBe(false)
  await expect(page.getByRole('list', { name: 'Steps of the import' })).toBeVisible()
})

test('a file that is not a zip is refused, and so is a zip that is not an archive', async () => {
  await page.goto(`${projectPath}/import`)
  await page.locator('input[type=file]').setInputFiles({
    name: 'notes.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('hello'),
  })
  await expect(page.getByRole('alert')).toContainText("notes.txt isn't a .zip file")

  await page.locator('input[type=file]').setInputFiles({
    name: 'broken.zip',
    mimeType: 'application/zip',
    buffer: Buffer.from('this is not an archive at all'),
  })
  // The server's own sentence, with the way back: the zone is there again.
  await expect(page.getByRole('alert')).toContainText(/zip|archive/i)
  await expect(page.getByRole('button', { name: /Drop the \.zip here/ })).toBeVisible()
})

test('review: what is left out and why, who will read it, and where it goes', async () => {
  await upload(vault, 'Obsidian')
  await expect(page).toHaveURL(/\/import\/[0-9a-f-]+$/)
  await expect(page.getByText('Obsidian vault')).toBeVisible()
  await expect(
    page.getByRole('list', { name: 'Steps of the import' }).getByRole('listitem').nth(1),
  ).toHaveAttribute('aria-current', 'step')

  await page.getByText("1 item won't be imported").click()
  await expect(page.getByText('.obsidian', { exact: true })).toBeVisible()
  await expect(page.getByText('Obsidian settings are not imported')).toBeVisible()
  await page.getByText('2 items will be only partly kept').click()
  await expect(page.getByText(/Link to “Missing page” kept as text/)).toBeVisible()

  // The level and who reads it are always in view.
  await expect(page.getByLabel('Confidentiality level')).toHaveValue('10')
  const audience = page.locator('p[aria-live=polite]')
  await expect(audience).toContainText('Internal')
  await expect(audience).toContainText('1 person in Atlas will be able to read the imported pages.')

  // A parent that is more confidential raises the level, and the level cannot go under it.
  await page.getByRole('button', { name: 'Change' }).click()
  const picker = page.getByRole('dialog', { name: 'Where should the pages go?' })
  await picker.getByRole('radio', { name: 'Handbook' }).click()
  await picker.getByRole('button', { name: 'Use this place' }).click()
  await expect(page.getByLabel('Confidentiality level')).toHaveValue(String(RESTRICTED))
  await expect(audience).toContainText('Restricted')
  await expect(page.getByText('Not lower than the page it goes into.')).toBeVisible()
  const options = await page.getByLabel('Confidentiality level').locator('option').allTextContents()
  expect(options.join(' ')).not.toMatch(/Internal|Public/)

  await page.getByRole('button', { name: 'Change' }).click()
  await page.getByRole('dialog').getByRole('radio', { name: 'Top level of Atlas' }).click()
  await page.getByRole('button', { name: 'Use this place' }).click()
  // Another parent never lowers the level on its own: lowering it is a choice.
  await expect(page.getByLabel('Confidentiality level')).toHaveValue(String(RESTRICTED))
  await page.getByLabel('Confidentiality level').selectOption('10')
  await expect(page.getByLabel('Confidentiality level')).toHaveValue('10')
})

test('confirming starts it, and leaving does not stop it: the dock keeps it in sight', async () => {
  // The import is left while it runs. A small archive can be done before the screen changes,
  // and an import page that has shown the end rightly lets the dock go: so the news of the
  // import waits, as from a slow server, until the person is elsewhere.
  let arrived!: () => void
  const elsewhere = new Promise<void>((resolve) => (arrived = resolve))
  const news = /\/api\/v1\/imports\/[0-9a-f-]+$/
  await page.route(news, async (route) => {
    if (route.request().method() === 'GET') await elsewhere
    await route.fallback()
  })
  await page.getByRole('button', { name: /^Import \d+ pages$/ }).click()
  await expect(
    page.getByRole('heading', { name: 'Importing obsidian-vault.zip', level: 1 }),
  ).toBeVisible()
  // Straight to another screen, whatever step the import is at.
  await goTo(page, 'Memories')
  await expect(page).toHaveURL(/\/memories/)
  await expect(dock()).toBeVisible()
  await expect(dock().getByText('Import from Obsidian')).toBeVisible()
  arrived()
  await page.unroute(news)
  await expect(dock().getByText(/pages created/)).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('status').filter({ hasText: 'Import finished' })).toBeVisible()

  await dock().getByRole('link', { name: 'Open report' }).click()
  await expect(page.getByRole('heading', { name: 'Import finished', level: 1 })).toBeVisible()
  // Seeing the end here lets the dock go.
  await expect(dock()).toHaveCount(0)
})

test('the report says what was made, what was not, and opens the imported pages', async () => {
  await expect(page.getByText('obsidian-vault.zip is imported')).toBeVisible()
  const counts = page.getByRole('definition')
  await expect(counts.first()).toHaveText('7')
  await page.getByText('1 item was left out').click()
  await expect(page.getByText('Obsidian settings are not imported')).toBeVisible()
  await page.getByText('2 items were only partly kept').click()
  await expect(page.getByText(/Embedded note “Roadmap” is shown as a link/)).toBeVisible()
  await page.getByText('7 pages created').click()
  await expect(page.getByRole('link', { name: 'Welcome' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Kickoff' })).toBeVisible()
  await expect(page.getByText(/You can undo it until/)).toBeVisible()

  await page.getByRole('link', { name: 'Open imported pages' }).click()
  await expect(page).toHaveURL(/\/pages\/[0-9a-f-]+$/)
  await expect(page.getByRole('textbox', { name: 'Title' })).toHaveValue('Vault')
})

test('the history lists the import with who, when and how it ended', async () => {
  await page.goto(`${projectPath}/import`)
  const history = page.getByRole('region', { name: 'Earlier imports' })
  const row = history.getByRole('listitem').filter({ hasText: 'obsidian-vault.zip' })
  await expect(row).toContainText('Obsidian vault')
  await expect(row).toContainText('by you')
  await expect(row).toContainText('7 pages, 1 attachment')
  await expect(row.getByText('Done', { exact: true })).toBeVisible()
  await row.getByRole('link', { name: /Open report/ }).click()
  await expect(page.getByRole('heading', { name: 'Import finished', level: 1 })).toBeVisible()
})

test('importing the same archive again is warned about, and can be discarded', async () => {
  await upload(vault, 'Obsidian')
  await expect(page.getByText('Imported before.')).toBeVisible()
  await expect(page.getByText(/You already imported this archive on/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open that import' })).toBeVisible()
  await page.getByRole('button', { name: 'Discard this import' }).click()
  await expect(page).toHaveURL(/\/import$/)
  const history = page.getByRole('region', { name: 'Earlier imports' })
  await expect(history.getByText('Discarded')).toBeVisible()
})

test('undo says exactly what goes to the trash, and the pages can be found there', async () => {
  await page.goto(`${projectPath}/import`)
  await page
    .getByRole('region', { name: 'Earlier imports' })
    .getByRole('listitem')
    .filter({ hasText: 'Done' })
    .getByRole('link', { name: /Open report/ })
    .click()
  await page.getByRole('button', { name: 'Undo import' }).click()
  const dialog = page.getByRole('dialog', { name: 'Undo this import?' })
  await expect(dialog).toContainText('“Vault” and the 6 pages inside it go to the trash of Atlas.')
  await expect(dialog).toContainText('Pages added inside them since the import go too.')
  await expect(dialog).toContainText('you can restore it all from the trash for 30 days')
  await dialog.getByRole('button', { name: 'Move to trash' }).click()
  await expect(page.getByRole('heading', { name: 'Import undone', level: 1 })).toBeVisible()
  await page.getByRole('link', { name: 'Open the trash' }).click()
  await expect(page.getByText('Vault').first()).toBeVisible()
  // The tree no longer shows it.
  await expect(
    page.getByRole('complementary', { name: 'Workspace' }).getByRole('link', { name: 'Vault' }),
  ).toHaveCount(0)
})

test('a Notion export: hashes become titles and the table is a database', async () => {
  await upload(notion, 'Notion')
  await expect(page.getByText('Notion export', { exact: true })).toBeVisible()
  const databases = page.getByRole('term').filter({ hasText: 'Databases' })
  await expect(databases).toBeVisible()
  await expect(page.getByRole('definition').nth(1)).toHaveText('1')
  await page.getByRole('button', { name: /^Import \d+ pages$/ }).click()
  await expect(page.getByRole('heading', { name: 'Import finished', level: 1 })).toBeVisible({
    timeout: 20_000,
  })
  await page.getByText(/\d+ pages created/).click()
  await expect(page.getByRole('link', { name: 'Product plan', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Meeting notes', exact: true })).toBeVisible()
  await expect(page.getByText(/[0-9a-f]{32}/)).toHaveCount(0)
})

test('the palette and the pages menu start an import where you are', async () => {
  await page.goto(projectPath)
  await expect(page.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('option', { name: 'Import from Notion into Atlas' }).click()
  await expect(page).toHaveURL(/\/import\?source=notion/)
  await expect(page.getByRole('radio', { name: /Notion/ })).toBeChecked()
  await page.goto(projectPath)
  await expect(page.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('option', { name: 'Import from Obsidian into Atlas' }).click()
  await expect(page.getByRole('radio', { name: /Obsidian/ })).toBeChecked()

  // The menu of a page in the tree imports inside that page.
  await page.getByRole('button', { name: 'Only Import Lab', exact: true }).click()
  const tree = page.getByRole('complementary', { name: 'Workspace' })
  await tree.getByRole('link', { name: 'Handbook' }).hover()
  await tree.getByRole('button', { name: 'Actions for Handbook' }).click()
  await page.getByRole('menuitem', { name: 'Import into this page…' }).click()
  await expect(page).toHaveURL(new RegExp(`/import\\?parent=${handbookId}`))
  await expect(page.getByRole('button', { name: /Drop the \.zip here/ })).toBeVisible()
  await page.locator('input[type=file]').setInputFiles(notion)
  await expect(page.getByRole('heading', { name: 'Review before importing' })).toBeVisible()
  await expect(page.getByText('Handbook', { exact: true }).first()).toBeVisible()
  await expect(page.getByLabel('Confidentiality level')).toHaveValue(String(RESTRICTED))
  await page.getByRole('button', { name: 'Discard this import' }).click()
})

test('in Italian, and on a phone, the flow still reads and fits', async ({ browser }) => {
  await page.goto(`${projectPath}/import?lang=it`)
  await expect(
    page.getByRole('heading', { name: 'Importa da Notion o Obsidian', level: 1 }),
  ).toBeVisible()
  await expect(page.getByText('Come esportare da Notion')).toBeVisible()
  await expect(page.getByRole('button', { name: /Trascina qui il \.zip/ })).toBeVisible()
  await page.goto(`${projectPath}/import?lang=en`)

  const phone = await browser.newContext({ viewport: { width: 390, height: 844 } })
  await phone.request.post('/api/v1/auth/login', {
    data: { email: ada.email, password: ada.password },
  })
  const small = await phone.newPage()
  await small.goto(`${projectPath}/import`)
  await small.locator('input[type=file]').setInputFiles(vault)
  await expect(small.getByRole('heading', { name: 'Review before importing' })).toBeVisible()
  await small.getByText("1 item won't be imported").click()
  await expect(small.getByRole('button', { name: /^Import \d+ pages$/ })).toBeVisible()
  const overflow = await small.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  await small.getByRole('button', { name: 'Discard this import' }).click()
  await phone.close()
})
