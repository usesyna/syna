import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

async function create<T>(request: APIRequestContext, path: string, data: object): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

test('an MCP file survives reopening an empty row with a warm editor', async ({ page }) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'MCP uploads', 'mcp-uploads')
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  const database = await create<{ id: string }>(request, `projects/${project.id}/databases`, {
    title: 'Tasks',
  })
  const row = await create<{ id: string }>(request, `databases/${database.id}/rows`, {
    title: 'Release notes',
  })
  const { token } = await create<{ token: string }>(request, 'auth/tokens', {
    name: 'Upload test',
    read_only: false,
  })

  const base = `/w/${workspace.slug}/p/${project.slug}/pages`
  const rowUrl = `${base}/${row.id}`
  await page.goto(rowUrl)
  const editor = page.locator('.bn-editor[contenteditable="true"]')
  await expect(editor).toBeVisible()
  await page.getByRole('link', { name: 'Back to table' }).click()
  await expect(page).toHaveURL(`${base}/${database.id}`)
  await expect(editor).toHaveCount(0)

  const filename = 'release-notes.txt'
  const upload = await request.post('/mcp', {
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json, text/event-stream' },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: {
        name: 'upload_file',
        arguments: {
          page_id: row.id,
          filename,
          content_base64: Buffer.from('Ship on Friday.').toString('base64'),
        },
      },
    },
  })
  expect(upload.ok(), await upload.text()).toBe(true)
  expect(await upload.text()).toContain('attachment_id')
  const revisions = await (await request.get(`/api/v1/pages/${row.id}/revisions`)).json()
  expect(revisions[0].kind).toBe('manual')
  const revision = await request.get(`/api/v1/pages/${row.id}/revisions/${revisions[0].id}`)
  expect(await revision.text()).toContain(filename)

  const tableRow = page.locator(`[data-database-row-id="${row.id}"]`)
  await tableRow.locator('[data-col="0"]').hover()
  await tableRow.getByRole('button', { name: 'Open', exact: true }).click()
  await page.getByRole('button', { name: 'Open as page' }).click()
  await expect(page).toHaveURL(rowUrl)
  await expect(editor).toContainText(filename)
  await page.reload()
  await expect(editor).toContainText(filename)
  const stored = await request.get(`/api/v1/pages/${row.id}/content`)
  expect(await stored.text()).toContain(filename)
})
