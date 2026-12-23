import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test.use({
  permissions: ['microphone'],
  launchOptions: {
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  },
})

// A voice message is recorded beside the text and played where it was posted.
test('a voice message is recorded, sent and played', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Voices', 'voices')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'calls' } })
  ).json()
  await page.goto(`/messages/${channel.id}`)
  await page.getByRole('button', { name: 'Record a voice message' }).click()
  const timer = page.getByRole('timer', { name: 'Recording' })
  await expect(timer).toHaveText('0:02')
  // A discarded recording leaves nothing behind.
  await page.getByRole('button', { name: 'Discard the recording' }).click()
  await expect(page.getByRole('list', { name: 'Files to send' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Record a voice message' }).click()
  await expect(timer).toHaveText('0:02')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-rec.png` })
  await page.getByRole('button', { name: 'Finish the recording' }).click()
  await expect(page.getByText(/^voice-.*\.webm$/)).toBeVisible()
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await page.getByRole('button', { name: 'Listen' }).click()
  const audio = page.locator('audio')
  await expect
    .poll(() => audio.evaluate((node: HTMLAudioElement) => node.currentTime))
    .toBeGreaterThan(0)
  expect(await audio.evaluate((node: HTMLAudioElement) => node.error)).toBeNull()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-play.png` })

  // It can be moved along its wave, and starts again from the beginning once it ends.
  const position = page.getByRole('slider', { name: 'Position' })
  await page.getByRole('button', { name: 'Pause' }).click()
  await position.focus()
  await page.keyboard.press('Home')
  await expect.poll(() => audio.evaluate((node: HTMLAudioElement) => node.currentTime)).toBe(0)
  await position.click()
  await expect
    .poll(() => audio.evaluate((node: HTMLAudioElement) => node.currentTime))
    .toBeGreaterThan(0.5)
  await page.getByRole('button', { name: /^Speed 1×/ }).click()
  await page.getByRole('button', { name: 'Listen' }).click()
  await expect(page.getByRole('button', { name: 'Listen' })).toBeVisible()
  await expect(position).toHaveValue('0')
  expect(problems).toEqual([])
})
