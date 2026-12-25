import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test.use({ timezoneId: 'Europe/Rome' })

// "9:00" in a workspace is the clock its people read, chosen in Settings.
test('an admin sets the time zone of the workspace', async ({ page }) => {
  const problems = watchConsole(page)
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Clocks', 'clocks')
  await page.goto(`/w/${workspace.slug}/settings/general`)
  const zone = page.getByLabel('Time zone')
  await expect(zone).toHaveValue('UTC')
  await page.getByRole('button', { name: 'Use Europe/Rome, the one of this device' }).click()
  // The toast, and the same words for screen readers.
  await expect(page.getByText('Time zone set to Europe/Rome').first()).toBeVisible()
  await expect(zone).toHaveValue('Europe/Rome')
  await page.reload()
  await expect(zone).toHaveValue('Europe/Rome')
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT })
  expect(problems).toEqual([])
})
