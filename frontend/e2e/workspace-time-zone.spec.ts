import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test.use({ timezoneId: 'Europe/Rome' })

// "9:00" in a workspace is the clock its people read, chosen in Settings.
test('an admin sets the time zone of the workspace', async ({ page }) => {
  const problems = watchConsole(page)
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Clocks', 'clocks')
  await page.goto(`/w/${workspace.slug}/settings/general`)
  const line = page.locator('[data-line="ws.timeZone"]')
  const open = line.getByRole('button', { name: /^Time zone/ })
  const zone = line.getByRole('combobox', { name: 'Time zone' })
  await open.click()
  await expect(zone).toHaveValue('UTC')
  await page.getByRole('button', { name: /Rome, the one of this device/ }).click()
  await expect(line.getByRole('status').first()).toContainText('Saved')
  await expect(open).toContainText('Rome')
  await page.reload()
  await open.click()
  await expect(zone).toHaveValue('Europe/Rome')
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT })
  expect(problems).toEqual([])
})
