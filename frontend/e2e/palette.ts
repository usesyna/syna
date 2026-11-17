import { expect } from '@playwright/test'
import type { Page } from '@playwright/test'

/**
 * Goes to a page of the workspace the way a person does once it has no entry at
 * the top of the sidebar: ⌘K, its name, Enter on the "Go to" row.
 */
export async function goTo(page: Page, name: string) {
  await page.keyboard.press('ControlOrMeta+k')
  const palette = page.getByRole('dialog')
  await palette.getByRole('combobox').fill(name)
  const option = palette
    .getByRole('group', { name: 'Go to' })
    .getByRole('option', { name, exact: true })
  await expect(option).toBeVisible()
  await option.click()
}
