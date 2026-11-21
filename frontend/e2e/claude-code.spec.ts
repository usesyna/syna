import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

test('Claude Code setup updates the command and offers the bundle and skill', async ({ page }) => {
  await signInAdmin(page.request)
  await createWorkspace(page.request, 'Code Lab', 'code-lab')
  await page.goto('/settings/you/tokens')
  await page.getByRole('link', { name: 'Connect Claude Code' }).click()
  await expect(page.getByRole('heading', { name: 'Connect Claude Code', level: 1 })).toBeVisible()
  await page.getByLabel('Workspace', { exact: true }).selectOption({ label: 'Code Lab' })
  await page.getByRole('checkbox', { name: /Save at the end/ }).uncheck()
  await page.getByRole('checkbox', { name: /Session diary/ }).uncheck()
  await expect(page.getByText(/Claude Code token · Read only/)).toBeVisible()
  await expect(page.getByLabel('Terminal, in the repository')).toHaveText(/curl .* \| sh/)
  await page.getByText('Show what it adds to .claude/settings.local.json').click()
  await expect(page.locator('details[open] pre')).toContainText('SessionStart')
  await expect(page.locator('details[open] pre')).not.toContainText('SessionEnd')
  await page.getByRole('button', { name: 'Download the files' }).click()
  await expect(page.getByRole('button', { name: 'Download token' })).toBeEnabled()

  const bundle = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download all as ZIP' }).click()
  expect((await bundle).suggestedFilename()).toBe('syna-claude-code.zip')
  const skill = page.waitForEvent('download')
  await page.getByRole('link', { name: 'Download the skill' }).click()
  expect((await skill).suggestedFilename()).toBe('syna-skill.zip')

  await page.getByRole('link', { name: 'Tokens and agents', exact: true }).last().click()
  await page.getByRole('button', { name: 'Claude Code', exact: true }).click()
  await expect(page.getByText('Context at start', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Change hooks' }).click()
  await expect(page.getByRole('checkbox', { name: /Context at start/ })).toBeChecked()
  await expect(page.getByRole('checkbox', { name: /Save at the end/ })).not.toBeChecked()
})
