import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import { pdf } from './documents'

// Must match e2e/stack.py and the first account of app.spec.ts.
const SETUP_TOKEN = 'e2e-setup-token'
const ada = { name: 'Ada Lovelace', email: 'ada@example.com', password: 'analytical-engine' }
const WORKSPACE = 'files-lab'

// One story, told in order, in a workspace of its own.
test.describe.configure({ mode: 'serial' })

let context: BrowserContext
let page: Page

interface Payload {
  name: string
  mimeType: string
  buffer: Buffer
}

const policy: Payload = {
  name: 'security-policy.pdf',
  mimeType: 'application/pdf',
  buffer: pdf('Passwords rotate every 90 days. Contact the security team for exceptions.'),
}
const scan: Payload = { name: 'scanned-contract.pdf', mimeType: 'application/pdf', buffer: pdf('') }
const notes: Payload = {
  name: 'meeting-notes.txt',
  mimeType: 'text/plain',
  buffer: Buffer.from('Ship the import flow this quarter.'),
}
const broken: Payload = {
  name: 'broken.docx',
  mimeType: 'application/octet-stream',
  buffer: Buffer.from('PK\u0003\u0004 not really a Word file'),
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

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext()
  page = await context.newPage()
  await signIn(context.request)
  const workspace = (await (
    await context.request.post('/api/v1/workspaces', {
      data: { name: 'Files Lab', slug: WORKSPACE },
    })
  ).json()) as { id: string }
  await context.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Atlas', default_level_rank: 10 },
  })
})

test.afterAll(async () => {
  await context?.close()
})

/** Starts dragging files over the window, as the operating system does. */
async function dragOver(target: Page, files: Payload[], type: 'dragenter' | 'drop') {
  const transfer = await target.evaluateHandle(
    (entries) => {
      const data = new DataTransfer()
      for (const entry of entries) {
        const bytes = Uint8Array.from(atob(entry.base64), (char) => char.charCodeAt(0))
        data.items.add(new File([bytes], entry.name, { type: entry.mimeType }))
      }
      return data
    },
    files.map((file) => ({
      name: file.name,
      mimeType: file.mimeType,
      base64: file.buffer.toString('base64'),
    })),
  )
  await target.dispatchEvent('body', type, { dataTransfer: transfer })
}

const dock = () => page.getByRole('region', { name: 'Uploads and imports' })

test('upload from the dialog: level first, then progress, then the state of every file', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await expect(page.getByRole('heading', { name: 'Nothing remembered yet' })).toBeVisible()
  await page.getByRole('button', { name: 'Upload files' }).first().click()

  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  // The drop zone is a button: Enter opens the file picker. The browser reports the picker
  // only once the waiting has told it to: the waiting starts before the round trips of the
  // focus check, not right before the key.
  const chooser = page.waitForEvent('filechooser')
  await expect(dialog.getByRole('button', { name: /Drop files here/ })).toBeFocused()
  await page.keyboard.press('Enter')
  await (await chooser).setFiles([policy, scan, notes, broken])

  await expect(dialog.getByRole('list', { name: 'Chosen files' })).toContainText(
    'security-policy.pdf',
  )
  await expect(dialog.getByRole('list', { name: 'Chosen files' })).toContainText('PDF')
  await expect(dialog.getByText(/^4 files ·/)).toBeVisible()
  // The safe default is the project's own level, and it says who can read.
  await expect(dialog.getByLabel('Confidentiality level')).toHaveValue('10')
  await expect(dialog).toContainText(
    'Everyone in General cleared for Internal will be able to read',
  )
  await dialog.getByRole('button', { name: 'Upload 4 files' }).click()
  await expect(dialog).toHaveCount(0)

  await expect(dock()).toBeVisible()
  await expect(dock().getByText('Text ready', { exact: true })).toHaveCount(2, { timeout: 20_000 })
  await expect(dock().getByText('No text found', { exact: true })).toBeVisible()
  await expect(dock().getByText("Couldn't read the text", { exact: true })).toBeVisible()
  // The explanation says what happened and what to do next.
  await expect(dock()).toContainText('may be a scan')
  await expect(dock().getByRole('button', { name: 'Read again' })).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: 'need a look' })).toBeVisible()

  // The files are in the memory list, with the level they were given.
  const list = page.getByRole('list', { name: 'Memories' })
  await expect(list.getByRole('link', { name: /security-policy\.pdf/ })).toBeVisible()
  await expect(list.getByRole('link', { name: /broken\.docx/ })).toBeVisible()
})

test('the tray follows the person around and can be folded', async () => {
  await page.getByRole('link', { name: 'Ask Syna' }).click()
  await expect(page).toHaveURL(/\/ask/)
  await expect(dock()).toBeVisible()
  const toggle = dock().getByRole('button', { expanded: true })
  await toggle.click()
  await expect(dock().getByRole('button', { expanded: false })).toBeVisible()
  await expect(dock().getByText('security-policy.pdf')).toHaveCount(0)
  await dock().getByRole('button', { expanded: false }).click()
  await expect(dock().getByText('security-policy.pdf')).toBeVisible()
  await dock().getByRole('button', { name: 'Clear the finished ones' }).click()
  await expect(dock()).toHaveCount(0)
})

test('a file shows its details, its text and a way to read it again', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await page.getByRole('link', { name: /security-policy\.pdf/ }).click()
  const panel = page.getByRole('complementary', { name: 'Memory' })
  await expect(panel.getByRole('heading', { name: 'security-policy.pdf' })).toBeVisible()
  const file = panel.getByRole('region', { name: 'File' })
  await expect(file).toContainText('PDF')
  await expect(file).toContainText('1 page')
  await expect(file).toContainText('Text ready')
  await expect(panel).toContainText('Passwords rotate every 90 days')
  await expect(panel).toContainText('Uploaded by you')
  const download = file.getByRole('link', { name: /Download security-policy\.pdf/ })
  await expect(download).toHaveAttribute('href', /\/api\/v1\/attachments\/[0-9a-f-]+\/content$/)
  const response = await context.request.get((await download.getAttribute('href'))!)
  expect(response.ok()).toBe(true)

  await page.getByRole('link', { name: /broken\.docx/ }).click()
  await expect(panel.getByRole('heading', { name: 'broken.docx' })).toBeVisible()
  await expect(panel).toContainText("Couldn't read the text")
  const retry = page.waitForRequest(
    (request) => request.method() === 'POST' && /\/file\/extraction$/.test(request.url()),
  )
  await panel.getByRole('button', { name: 'Read the text again' }).click()
  await retry
  // It fails again, the same way, and says so again.
  await expect(panel).toContainText("Couldn't read the text", { timeout: 20_000 })
})

test('too many files and files over the limit are named before anything is sent', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await expect(page.getByRole('button', { name: 'Upload files' }).first()).toBeVisible()
  await page.keyboard.press('u')
  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  const many = Array.from({ length: 21 }, (_, index) => ({
    name: `file-${String(index).padStart(2, '0')}.txt`,
    mimeType: 'text/plain',
    buffer: Buffer.from(`file ${index}`),
  }))
  await dialog.locator('input[type=file]').setInputFiles(many)
  await expect(dialog.getByText(/^20 files ·/)).toBeVisible()
  await expect(dialog.getByRole('status')).toContainText('file-20.txt was left out')
  await expect(dialog.getByRole('status')).toContainText('20 files at a time')

  await dialog.locator('input[type=file]').setInputFiles({
    name: 'recording.bin',
    mimeType: 'application/octet-stream',
    buffer: Buffer.alloc(26 * 1024 * 1024),
  })
  // Twenty are chosen already, so the count refuses it first; remove one and add it again.
  await dialog.getByRole('button', { name: 'Remove file-00.txt' }).click()
  await dialog.locator('input[type=file]').setInputFiles({
    name: 'recording.bin',
    mimeType: 'application/octet-stream',
    buffer: Buffer.alloc(26 * 1024 * 1024),
  })
  await expect(dialog.getByRole('status')).toContainText('recording.bin is larger than 25 MB')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
})

test('a file dropped anywhere on the list asks for the project and level before it goes', async () => {
  await page.goto(`/w/${WORKSPACE}/memories`)
  await expect(page.getByRole('button', { name: 'Upload files' }).first()).toBeVisible()
  await dragOver(page, [notes], 'dragenter')
  const overlay = page.getByText('Drop to add to memory')
  await expect(overlay).toBeVisible()
  await expect(page.getByText('before anything is uploaded')).toBeVisible()
  await dragOver(page, [notes, policy], 'drop')
  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  await expect(dialog.getByRole('list', { name: 'Chosen files' })).toContainText(
    'meeting-notes.txt',
  )
  await expect(dialog.getByText(/^2 files ·/)).toBeVisible()
  await expect(dialog.getByLabel('Project')).toHaveValue(/.+/)
  await expect(dialog.getByLabel('Confidentiality level')).toHaveValue('10')
  await expect(overlay).toBeHidden()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  // Nothing was uploaded by the drop alone.
  await expect(
    page.getByRole('list', { name: 'Memories' }).getByRole('link', { name: /meeting-notes/ }),
  ).toHaveCount(1)
})

test('a slow upload shows real progress and can be cancelled', async () => {
  const slow = await context.newPage()
  const session = await context.newCDPSession(slow)
  await session.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 10,
    downloadThroughput: -1,
    uploadThroughput: 200 * 1024,
  })
  await slow.goto(`/w/${WORKSPACE}/memories`)
  await expect(slow.getByRole('button', { name: 'Upload files' }).first()).toBeVisible()
  await slow.keyboard.press('u')
  const dialog = slow.getByRole('dialog', { name: 'Upload files' })
  await dialog.locator('input[type=file]').setInputFiles({
    name: 'town-hall.bin',
    mimeType: 'application/octet-stream',
    buffer: Buffer.alloc(3 * 1024 * 1024, 7),
  })
  await dialog.getByRole('button', { name: 'Upload 1 file' }).click()
  const tray = slow.getByRole('region', { name: 'Uploads and imports' })
  const bar = tray.getByRole('progressbar', { name: 'town-hall.bin' })
  await expect(bar).toBeVisible()
  await expect.poll(async () => Number(await bar.getAttribute('aria-valuenow'))).toBeGreaterThan(0)
  await expect.poll(async () => Number(await bar.getAttribute('aria-valuenow'))).toBeLessThan(100)
  await tray.getByRole('button', { name: 'Cancel the upload of town-hall.bin' }).click()
  await expect(tray.getByText('Cancelled')).toBeVisible()
  await expect(tray.getByRole('button', { name: 'Try again' })).toBeVisible()
  await slow.close()
  // Cancelled before it was whole: the server never made an item of it.
  await page.goto(`/w/${WORKSPACE}/memories`)
  await expect(page.getByRole('link', { name: /town-hall\.bin/ })).toHaveCount(0)
})

test('the palette offers the upload, and the screen speaks Italian', async () => {
  await page.goto(`/w/${WORKSPACE}/ask`)
  await expect(page.getByRole('button', { name: /Search or jump to/ })).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox', { name: /Search or jump to|Cerca o vai a/ }).fill('Upload')
  await page.getByRole('option', { name: /Upload files/ }).click()
  await expect(page).toHaveURL(/memories\?new=upload/)
  await expect(page.getByRole('dialog', { name: 'Upload files' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page).not.toHaveURL(/new=upload/)

  await page.goto(`/w/${WORKSPACE}/memories?lang=it`)
  await page.getByRole('button', { name: 'Carica file' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Carica file' })
  await expect(dialog).toContainText('Trascina qui i file')
  await expect(dialog).toContainText('Fino a 20 file, 25 MB ciascuno')
  await page.goto(`/w/${WORKSPACE}/memories?lang=en`)
})

test('on a phone the dialog and the tray fit the screen', async ({ browser }) => {
  const phone = await browser.newContext({ viewport: { width: 390, height: 844 } })
  await phone.request.post('/api/v1/auth/login', {
    data: { email: ada.email, password: ada.password },
  })
  const small = await phone.newPage()
  await small.goto(`/w/${WORKSPACE}/memories`)
  await small.getByRole('button', { name: 'Upload files' }).first().click()
  const dialog = small.getByRole('dialog', { name: 'Upload files' })
  await dialog.locator('input[type=file]').setInputFiles([notes, policy])
  await expect(dialog.getByRole('button', { name: 'Upload 2 files' })).toBeVisible()
  await dialog.getByRole('button', { name: 'Upload 2 files' }).click()
  await expect(small.getByRole('region', { name: 'Uploads and imports' })).toBeVisible()
  const overflow = await small.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  await phone.close()
})
