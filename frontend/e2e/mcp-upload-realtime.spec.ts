import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { pdf } from './documents'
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

  const filename = 'release-notes.pdf'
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
          mime_type: 'application/pdf',
          content_base64: pdf('Ship on Friday.').toString('base64'),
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
  const file = editor.locator('[data-content-type="file"]')
  const open = file.getByRole('button', { name: `Open ${filename}` })
  const thumbnail = file.locator('canvas')
  await expect(open).toBeVisible()
  await expect(thumbnail).toBeVisible()
  await expect(file).toContainText('1 page')
  await expect(file.getByRole('link', { name: `Download ${filename}` })).toHaveAttribute(
    'download',
    filename,
  )

  await open.press('Enter')
  const viewer = page.getByRole('dialog', { name: filename })
  await expect(viewer.locator('iframe')).toHaveAttribute('src', /^blob:/)
  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)

  await page.reload()
  await expect(thumbnail).toBeVisible()
  await file.getByRole('button', { name: 'File options' }).click()
  await page.getByRole('button', { name: 'Hide preview' }).click()
  await expect(thumbnail).toHaveCount(0)
  await expect(open).toBeVisible()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(thumbnail).toBeVisible()
  await page.getByRole('button', { name: 'Hide preview' }).click()
  await expect
    .poll(async () => (await request.get(`/api/v1/pages/${row.id}/content`)).text())
    .toContain('"showFilePreview":false')
  await page.reload()
  await expect(open).toBeVisible()
  await expect(thumbnail).toHaveCount(0)
  const stored = await request.get(`/api/v1/pages/${row.id}/content`)
  expect(await stored.text()).toContain(filename)

  await page.setViewportSize({ width: 390, height: 844 })
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await file.getByRole('button', { name: 'File options' }).click()
  await page.getByRole('button', { name: 'Show preview' }).click()
  await expect(thumbnail).toBeVisible()
  const bounds = (await open.locator('..').boundingBox())!
  const preview = (await thumbnail.boundingBox())!
  expect(bounds.width).toBeGreaterThan(240)
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(390)
  expect(preview.x + preview.width).toBeLessThan(bounds.x + bounds.width)
})
