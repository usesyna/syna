import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// Sections a person makes for their conversations: only in their own sidebar.
test('a person groups their conversations in sections of their own', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Sections', 'sections')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  for (const name of ['acme', 'internal']) {
    const made = await request.post(`/api/v1/projects/${projects[0].id}/channels`, {
      data: { name },
    })
    expect(made.ok()).toBe(true)
  }
  const saved = () =>
    page.waitForResponse(
      (response) =>
        response.url().endsWith(`/workspaces/${workspace.id}/sidebar`) &&
        response.request().method() === 'PUT' &&
        response.ok(),
    )
  await page.goto('/w/sections')
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await sidebar.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitemradio', { name: 'Only Sections' }).click()

  // From the menu of a conversation: a new section with it inside.
  await sidebar.getByRole('link', { name: 'acme' }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Move to section' }).click()
  await page.getByRole('menuitem', { name: 'New section…' }).click()
  const name = page.getByLabel('Name of the section')
  await expect(name).toBeFocused()
  await name.fill('Clients')
  let done = saved()
  await page.keyboard.press('Enter')
  await done
  const heading = sidebar.getByRole('button', { name: 'Clients', exact: true })
  await expect(heading).toBeVisible()
  const inside = page.locator(`[id="${await heading.getAttribute('aria-controls')}"]`)
  await expect(inside.getByRole('link')).toHaveText(['acme'])

  // The other one joins it, and it is there after a reload.
  await sidebar.getByRole('link', { name: 'internal' }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Move to section' }).click()
  done = saved()
  await page.getByRole('menuitem', { name: 'Clients', exact: true }).click()
  await done
  await page.reload()
  await expect(inside.getByRole('link')).toHaveText(['acme', 'internal'])
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-sections.png` })

  await heading.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Rename section' }).click()
  await name.fill('Customers')
  done = saved()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await done
  const renamed = sidebar.getByRole('button', { name: 'Customers', exact: true })
  await expect(renamed).toBeVisible()

  // Without the section, the conversations are back with their project.
  await renamed.click({ button: 'right' })
  done = saved()
  await page.getByRole('menuitem', { name: 'Remove section' }).click()
  await done
  await expect(renamed).toHaveCount(0)
  await expect(sidebar.getByRole('link', { name: 'acme' })).toBeVisible()
  await expect(sidebar.getByRole('link', { name: 'internal' })).toBeVisible()
  expect(problems).toEqual([])
})
