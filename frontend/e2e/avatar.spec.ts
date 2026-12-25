import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'
import { addMember, signedIn, signInAdmin } from './support'
import type { Person } from './support'

// A profile photo, told in order: chosen and framed, seen by everyone who sees the person at
// once, refused when it is not an image, removed and put back.
test.describe.configure({ mode: 'serial' })

const SHOTS = process.env.SYNA_E2E_SHOTS
const iris: Person = { name: 'Iris Vale', email: 'iris@example.com', password: 'iris-photo-one-1' }
const otto: Person = { name: 'Otto Brink', email: 'otto@example.com', password: 'otto-photo-one-1' }
const gil: Person = {
  name: 'Gil Guest',
  email: 'gil@partner.example.com',
  password: 'gil-guest-1-a',
}

let admin: BrowserContext
let irisContext: BrowserContext
let ottoContext: BrowserContext
let irisPage: Page
let ottoPage: Page
let slug: string
let channelId: string
let irisId: string
let ottoId: string
let image: Buffer
let photoUrl: string

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` })
}

const photoOf = (page: Page, userId: string) => page.locator(`img[src*="/users/${userId}/avatar"]`)

test.beforeAll(async ({ browser }) => {
  admin = await browser.newContext()
  await signInAdmin(admin.request)
  const workspace = await (
    await admin.request.post('/api/v1/workspaces', { data: { name: 'Photo Lab' } })
  ).json()
  slug = workspace.slug
  const project = await (
    await admin.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Studio', visibility: 'workspace', default_level_rank: 10 },
    })
  ).json()
  channelId = (
    await (
      await admin.request.post(`/api/v1/projects/${project.id}/channels`, {
        data: { name: 'darkroom' },
      })
    ).json()
  ).id
  await addMember(admin.request, browser, workspace.id, iris)
  await addMember(admin.request, browser, workspace.id, otto)
  irisContext = await signedIn(browser, iris)
  ottoContext = await signedIn(browser, otto)
  irisId = (await (await irisContext.request.get('/api/v1/auth/me')).json()).user.id
  ottoId = (await (await ottoContext.request.get('/api/v1/auth/me')).json()).user.id
  expect((await irisContext.request.post(`/api/v1/conversations/${channelId}/join`)).ok()).toBe(
    true,
  )
  // A guest of the channel: they see Iris, who is in it, and not Otto, who is not.
  const invited = await admin.request.post(`/api/v1/workspaces/${workspace.id}/guests`, {
    data: { emails: [gil.email], conversation_ids: [channelId] },
  })
  expect(invited.ok()).toBe(true)
  const token = (await invited.json()).invites[0].token as string
  const gilContext = await browser.newContext()
  const accepted = await gilContext.request.post(`/api/v1/auth/invites/${token}/accept`, {
    data: { name: gil.name, password: gil.password },
  })
  expect(accepted.ok()).toBe(true)
  await gilContext.request.post('/api/v1/auth/logout')
  await gilContext.close()

  irisPage = await irisContext.newPage()
  ottoPage = await ottoContext.newPage()
  // A landscape photo, as a phone would take it, drawn by the browser.
  await irisPage.goto('/settings/you/profile?open=you.photo')
  const data = await irisPage.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 900
    canvas.height = 600
    const context = canvas.getContext('2d')!
    const gradient = context.createLinearGradient(0, 0, 900, 600)
    gradient.addColorStop(0, '#2f6f5e')
    gradient.addColorStop(1, '#f2c38b')
    context.fillStyle = gradient
    context.fillRect(0, 0, 900, 600)
    context.fillStyle = '#fff6e8'
    context.beginPath()
    context.arc(450, 260, 140, 0, Math.PI * 2)
    context.fill()
    return canvas.toDataURL('image/png').split(',')[1]!
  })
  image = Buffer.from(data, 'base64')
})

test.afterAll(async () => {
  await irisContext?.close()
  await ottoContext?.close()
  await admin?.close()
})

test('a person frames a photo and everyone who sees her sees it at once', async () => {
  // Otto has the people of the workspace open before the photo exists.
  await ottoPage.goto(`/settings/w/${slug}/people`)
  await expect(ottoPage.getByText(iris.name).first()).toBeVisible()
  await expect(photoOf(ottoPage, irisId)).toHaveCount(0)

  await irisPage.goto('/settings/you/profile?open=you.photo')
  await irisPage.locator('input[type="file"]').setInputFiles({
    name: 'holiday.png',
    mimeType: 'image/png',
    buffer: image,
  })
  const dialog = irisPage.getByRole('dialog', { name: 'Frame your photo' })
  await expect(dialog).toBeVisible()
  const area = dialog.getByRole('group', { name: /Photo position/ })
  // The photo is drawn in the square, and the keys move it.
  const framed = area.locator('img')
  await expect(framed).toBeVisible()
  const before = await framed.getAttribute('style')
  await area.focus()
  await irisPage.keyboard.press('ArrowLeft')
  await expect(framed).not.toHaveAttribute('style', before!)
  await irisPage.keyboard.press('+')
  await expect(dialog.getByRole('slider', { name: 'Zoom' })).toHaveValue('1.25')
  await shot(irisPage, 'avatar-crop')
  await dialog.getByRole('button', { name: 'Save photo' }).click()
  await expect(irisPage.getByText('Photo saved', { exact: true })).toBeVisible()
  await expect(dialog).toHaveCount(0)

  // The profile and the account row of the sidebar draw it.
  const own = photoOf(irisPage, irisId)
  await expect(own.first()).toBeVisible()
  expect(await own.count()).toBeGreaterThanOrEqual(2)
  await shot(irisPage, 'avatar-profile')

  // What reached the server is the 512 × 512 crop, small, as WebP.
  const me = (await (await irisContext.request.get('/api/v1/auth/me')).json()).user
  photoUrl = me.avatar_url
  const served = await irisContext.request.get(photoUrl)
  expect(served.headers()['content-type']).toBe('image/webp')
  const body = await served.body()
  expect(body.length).toBeLessThan(512 * 1024)
  expect(body.subarray(8, 12).toString()).toBe('WEBP')

  // Otto sees it without loading the page again.
  await expect(photoOf(ottoPage, irisId).first()).toBeVisible()
})

test('her messages carry it, and a guest sees only the faces of the channel', async ({
  browser,
}) => {
  await irisContext.request.post(`/api/v1/conversations/${channelId}/messages`, {
    data: { body: 'Contact sheets are up.' },
  })
  await ottoPage.goto(`/w/${slug}/c/${channelId}`)
  await expect(ottoPage.getByText('Contact sheets are up.')).toBeVisible()
  await expect(photoOf(ottoPage, irisId).first()).toBeVisible()
  await shot(ottoPage, 'avatar-channel')

  // Otto has a photo too, set through the API with the crop Iris sent.
  const crop = await (await irisContext.request.get(photoUrl)).body()
  const put = await ottoContext.request.put('/api/v1/auth/me/avatar', {
    multipart: { image: { name: 'otto.webp', mimeType: 'image/webp', buffer: crop } },
  })
  expect(put.ok()).toBe(true)

  const guest = await signedIn(browser, gil)
  const guestPage = await guest.newPage()
  await guestPage.goto(`/w/${slug}/c/${channelId}`)
  await expect(guestPage.getByText('Contact sheets are up.')).toBeVisible()
  await expect(photoOf(guestPage, irisId).first()).toBeVisible()
  // Otto shares no conversation with the guest: his photo is not theirs to see.
  expect((await ottoContext.request.get(`/api/v1/users/${ottoId}/avatar`)).ok()).toBe(true)
  expect((await guest.request.get(`/api/v1/users/${ottoId}/avatar`)).status()).toBe(404)
  expect((await guest.request.get(photoUrl)).ok()).toBe(true)
  await guest.close()
})

test('what is not an image is refused in plain words', async () => {
  await irisPage.goto('/settings/you/profile?open=you.photo')
  await irisPage.locator('input[type="file"]').setInputFiles({
    name: 'notes.png',
    mimeType: 'image/png',
    buffer: Buffer.from('these are notes, not a photo'),
  })
  await expect(irisPage.getByRole('alert')).toContainText('This file is not an image Syna can read')
})

test('removing brings the initials back, and Undo puts the photo back', async () => {
  await irisPage.getByRole('button', { name: 'Remove' }).click()
  await expect(irisPage.getByText('Photo removed', { exact: true })).toBeVisible()
  await expect(photoOf(irisPage, irisId)).toHaveCount(0)
  await expect(photoOf(ottoPage, irisId)).toHaveCount(0)
  await irisPage.getByRole('button', { name: 'Undo' }).click()
  await expect(photoOf(irisPage, irisId).first()).toBeVisible()
  await expect(photoOf(ottoPage, irisId).first()).toBeVisible()
})
