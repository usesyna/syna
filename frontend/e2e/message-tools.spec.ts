import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { createWorkspace, openLine, signInAdmin, watchConsole } from './support'

// A deterministic model: never a real provider.
const MODEL_PORT = Number(process.env.SYNA_E2E_API_PORT ?? 8010) + 1300
let model: ChildProcess

test.beforeAll(() => {
  model = spawn('python3', ['e2e/fake_model.py', String(MODEL_PORT)], { stdio: 'ignore' })
})

test.afterAll(() => {
  model.kill()
})

// A camera and a microphone made by the browser.
test.use({
  launchOptions: {
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
  },
})

const composer = (page: Page) =>
  page.locator('section[aria-label] .syna-composer [contenteditable="true"]').first()

// Texts kept to insert again, translations, changes of tone, clips and GIFs, as one person uses them.
test('a person writes with snippets, the model, a clip and a GIF', async ({ page }) => {
  test.setTimeout(120_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Tools', 'tools')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'launch' } })
  ).json()

  await page.goto('/w/tools/settings/general')
  await openLine(page, 'ws.snippets')
  await page.getByRole('button', { name: 'New snippet' }).click()
  await page.getByLabel('Name', { exact: true }).last().fill('Follow-up')
  await page.getByRole('textbox', { name: 'Text', exact: true }).click()
  await page.keyboard.type('Thanks for the call:')
  await page.keyboard.press('Enter')
  await page.keyboard.type('- notes')
  await page.keyboard.press('Enter')
  await page.keyboard.type('next steps')
  await shot(page, 'snippet-dialog')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Edit Follow-up' })).toBeVisible()
  await shot(page, 'snippets')

  await page.goto('/settings/you/notifications')
  await openLine(page, 'you.keywords')
  await page.getByRole('textbox', { name: 'Add a word or a phrase' }).fill('Rossi')
  await shot(page, 'keywords')

  const created = await (
    await request.post(`/api/v1/projects/${projects[0].id}/pages`, { data: { title: 'Call' } })
  ).json()
  await page.goto(`/w/tools/p/${projects[0].slug}/pages/${created.id}`)
  const editor = page.locator('.syna-editor [contenteditable="true"]').first()
  await editor.click()
  await page.keyboard.type('/follow')
  await expect(page.getByRole('option', { name: /Follow-up/ })).toBeVisible()
  await shot(page, 'snippet-page', false)
  await page.keyboard.press('Enter')
  await expect(editor.getByText('next steps')).toBeVisible()

  await page.goto(`/messages/${channel.id}`)
  const box = composer(page)
  await box.click()
  await page.keyboard.type('/')
  await expect(page.getByRole('option', { name: /\/help/ })).toBeVisible()
  await page.keyboard.type('fol')
  await page.getByRole('option', { name: /Follow-up/ }).click()
  await expect(box.getByText('next steps')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Improve the text' })).toBeHidden()
  await page.keyboard.press('Enter')
  const message = page.locator('article', { hasText: 'next steps' })
  await expect(message).toBeVisible()

  await expect(async () => {
    const saved = await request.put(`/api/v1/workspaces/${workspace.id}/models/fast`, {
      data: {
        provider: 'openai_compatible',
        model: 'fake-fast',
        base_url: `http://127.0.0.1:${MODEL_PORT}/v1`,
        api_key: 'fake',
      },
    })
    expect(saved.ok()).toBe(true)
  }).toPass()
  await page.reload()
  await message.hover()
  await message.getByRole('button', { name: 'More', exact: false }).last().click()
  await page.getByRole('menuitem', { name: 'Translate' }).click()
  await expect(message.getByRole('region', { name: 'Translation' })).toContainText('Changed:')
  await shot(page, 'translation')

  await box.click()
  await page.keyboard.type('see you and/or call')
  await expect(page.getByRole('option')).toHaveCount(0)
  await page.getByRole('button', { name: 'Improve the text' }).click()
  await shot(page, 'writing', false)
  await page.getByRole('button', { name: 'Friendlier' }).click()
  await page.getByRole('button', { name: 'Replace' }).click()
  await expect(box).toHaveText('Changed: see you and/or call')

  await page.getByRole('button', { name: 'Add more' }).click()
  await page.getByRole('menuitem', { name: 'Record a video' }).click()
  await shot(page, 'clip-start')
  await page.getByRole('button', { name: 'Record yourself' }).click()
  await expect(page.getByRole('timer')).toContainText('0:02')
  await shot(page, 'clip-recording')
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByLabel('Your video')).toBeVisible()
  await shot(page, 'clip-preview')
  await page.getByRole('button', { name: 'Add to the message' }).click()
  await expect(page.getByText(/^clip-/).first()).toBeVisible()

  await page.getByRole('button', { name: 'Add more' }).click()
  await page.getByRole('menuitem', { name: 'GIFs of the workspace' }).click()
  await page.locator('input[accept="image/gif"]').setInputFiles({
    name: 'well-done.gif',
    mimeType: 'image/gif',
    buffer: Buffer.from('R0lGODlhAQABAPAAAP8AAAAAACH5BAAAAAAALAAAAAABAAEAAAICRAEAOw==', 'base64'),
  })
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  const gif = page.getByRole('button', { name: 'well done', exact: true })
  await expect(gif).toBeVisible()
  await shot(page, 'gifs')
  await gif.click()
  await expect(page.getByRole('dialog')).toBeHidden()
  const send = page.getByRole('button', { name: 'Send', exact: true })
  await expect(send).toBeEnabled()
  await send.click()
  const sent = page.locator('article', { hasText: 'Changed: see you' }).last()
  await expect(sent.getByRole('button', { name: 'Watch' })).toBeVisible()
  await sent.getByRole('button', { name: 'Watch' }).click()
  await expect
    .poll(() => sent.locator('video').evaluate((video: HTMLVideoElement) => video.readyState))
    .toBeGreaterThan(0)
  await expect(sent.locator('img')).not.toHaveCount(0)
  expect(problems).toEqual([])
})

/** For looking at the screens by hand: SYNA_E2E_SHOTS names a folder. */
async function shot(page: Page, name: string, phone = true) {
  const folder = process.env.SYNA_E2E_SHOTS
  if (!folder) return
  const full = page.viewportSize()!
  await page.waitForTimeout(400)
  await page.screenshot({ path: `${folder}/${name}.png` })
  // A menu closes when the window changes.
  if (!phone) return
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.setViewportSize({ width: 360, height: 740 })
  await page.waitForTimeout(600)
  await page.screenshot({ path: `${folder}/${name}-360-dark.png` })
  await page.setViewportSize(full)
  await page.emulateMedia({ colorScheme: 'light' })
  await page.waitForTimeout(200)
}
