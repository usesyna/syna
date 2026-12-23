import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

async function create<T = { id: string; slug: string }>(
  request: APIRequestContext,
  path: string,
  data: object,
): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

// A client has its chat beside its page, and it is the same one in Messages.
test('a row has its own chat', async ({ page }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Row chat', 'row-chat')
  const project = await create(request, `workspaces/${workspace.id}/projects`, {
    name: 'Work',
    visibility: 'workspace',
    default_level_rank: 10,
    fact_review_mode: 'auto',
  })
  const clients = await create(request, `projects/${project.id}/databases`, { title: 'Clients' })
  const row = await create(request, `databases/${clients.id}/rows`, { title: 'Acme' })

  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${row.id}`)
  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  await page.getByRole('button', { name: 'Start the chat' }).click()
  const write = page.getByRole('textbox', { name: 'Write about this row' })
  await write.click()
  await page.keyboard.type('They called about the invoice')
  await page.keyboard.press('Enter')
  const log = page.getByRole('log')
  await expect(log.getByText('They called about the invoice')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-page.png` })

  // In the side panel of its database the chat takes the place of the page.
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${clients.id}?row=${row.id}`)
  const peek = page.locator('[data-row-peek]')
  await peek.getByRole('button', { name: 'Chat', exact: true }).click()
  await expect(peek.getByText('They called about the invoice')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-peek.png` })
  await peek.getByRole('link', { name: 'Open in Messages' }).click()
  await expect(page).toHaveURL(/\/messages\//)
  await expect(page.getByRole('heading', { name: 'Acme' }).first()).toBeVisible()
  await expect(page.getByText('They called about the invoice').first()).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-messages.png` })
  expect(problems).toEqual([])
})
