import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'

async function post<T>(request: APIRequestContext, path: string, data: unknown): Promise<T> {
  const response = await request.post(path, { data })
  expect(response.ok(), `${path}: ${response.status()} ${await response.text()}`).toBe(true)
  return response.json() as Promise<T>
}

test('an editor publishes a form and a restored database requires fresh confirmation', async ({
  page,
  browser,
}) => {
  const request = page.request
  // The database specs share a worker and use the same instance administrator.
  const ada = { email: 'ada@example.com', password: 'analytical-engine' }
  const instance = await request.get('/api/v1/instance')
  expect(instance.ok()).toBe(true)
  if ((await instance.json()).setup_required) {
    await post(request, '/api/v1/auth/setup', {
      setup_token: 'e2e-setup-token',
      name: 'Ada Lovelace',
      ...ada,
    })
  } else {
    await post(request, '/api/v1/auth/login', ada)
  }
  const workspace = await post<{ id: string; slug: string }>(request, '/api/v1/workspaces', {
    name: 'Intake Lab',
  })
  const sharing = await request.patch(`/api/v1/workspaces/${workspace.id}/settings`, {
    data: { public_links: 'editors' },
  })
  expect(sharing.ok()).toBe(true)
  const project = await post<{ id: string; slug: string }>(
    request,
    `/api/v1/workspaces/${workspace.id}/projects`,
    { name: 'Intake', visibility: 'workspace', default_level_rank: 10 },
  )
  const database = await post<{ id: string }>(request, `/api/v1/projects/${project.id}/databases`, {
    title: 'Intake work queue',
  })
  const base = `/api/v1/databases/${database.id}`
  await post(request, `${base}/rows`, { title: 'Existing editor-only row' })
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${database.id}`)
  await page.getByRole('button', { name: 'Add a view' }).click()
  await page.getByRole('button', { name: 'Form', exact: true }).click()
  await page.getByRole('combobox', { name: 'Add field' }).selectOption('title')
  await page
    .locator('summary')
    .filter({ hasText: /^Name$/ })
    .click()
  await page.getByRole('textbox', { name: 'Field label' }).fill('Subject')
  await page.getByRole('textbox', { name: 'Confirmation message' }).fill('Thanks for the report.')
  await page.getByRole('button', { name: 'Save form' }).click()
  await expect(page.getByText('Form saved', { exact: true })).toBeVisible()
  await page.getByRole('switch', { name: 'Accept responses' }).click()
  await page.getByRole('button', { name: 'Preview public form' }).click()
  const preview = page.getByRole('dialog', { name: 'Preview public form' })
  await expect(preview.getByRole('textbox', { name: 'Subject' })).toBeVisible()
  await preview.getByRole('button', { name: 'Confirm and publish' }).click()
  const linkInput = page.getByRole('textbox', { name: 'Public form link' })
  await expect(linkInput).toBeVisible()
  const url = await linkInput.inputValue()

  const visitor = await browser.newContext()
  try {
    const publicPage = await visitor.newPage()
    await publicPage.goto(url)
    await expect(publicPage.getByRole('heading', { name: 'Form', exact: true })).toBeVisible()
    await expect(publicPage.getByText('Existing editor-only row')).toHaveCount(0)
    await publicPage.getByRole('textbox', { name: 'Subject' }).fill('New visitor report')
    await publicPage.getByRole('button', { name: 'Submit response' }).click()
    await expect(publicPage.getByRole('status')).toHaveText('Thanks for the report.')

    await page.getByRole('tab', { name: 'Table', exact: true }).click()
    await expect(page.getByText('New visitor report', { exact: true })).toBeVisible()
    await page.getByRole('tab', { name: 'Form', exact: true }).click()

    const databasePage = `/api/v1/pages/${database.id}`
    expect((await request.delete(databasePage)).status()).toBe(204)
    expect((await request.post(`${databasePage}/restore`)).status()).toBe(200)
    await publicPage.reload()
    await expect(publicPage.getByRole('heading', { name: 'Form unavailable' })).toBeVisible()

    await page.reload()
    await expect(page.getByRole('tab', { name: 'Form', exact: true })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await page.getByRole('button', { name: 'Preview public form' }).click()
    await preview.getByRole('button', { name: 'Confirm and publish' }).click()
    await expect(linkInput).toHaveValue(url)
    await publicPage.reload()
    await expect(publicPage.getByRole('textbox', { name: 'Subject' })).toBeVisible()

    await page.getByRole('switch', { name: 'Accept responses' }).click()
    await expect(page.getByRole('switch', { name: 'Accept responses' })).not.toBeChecked()
    await publicPage.reload()
    await expect(publicPage.getByRole('heading', { name: 'Form unavailable' })).toBeVisible()
  } finally {
    await visitor.close()
  }
})
