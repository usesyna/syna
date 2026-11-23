import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { pdf } from './documents'
import { createWorkspace, signInAdmin } from './support'

async function create<T>(request: APIRequestContext, path: string, data: object): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

async function uploadPdf(
  request: APIRequestContext,
  token: string,
  pageId: string,
  filename: string,
) {
  const upload = await request.post('/mcp', {
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json, text/event-stream' },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: {
        name: 'upload_file',
        arguments: {
          page_id: pageId,
          filename,
          mime_type: 'application/pdf',
          content_base64: pdf('Ship on Friday.').toString('base64'),
        },
      },
    },
  })
  expect(upload.ok(), await upload.text()).toBe(true)
  expect(await upload.text()).toContain('attachment_id')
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
  await uploadPdf(request, token, row.id, filename)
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
  const open = file.getByRole('button', { name: `Quick Look: ${filename}` })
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
  await expect(viewer.getByRole('img', { name: 'PDF page 1' })).toBeVisible()
  await expect(viewer.getByRole('link', { name: 'Open in new tab' })).toHaveAttribute(
    'href',
    /^blob:/,
  )
  await page.keyboard.press('ControlOrMeta+Equal')
  await expect(viewer.getByLabel('Zoom', { exact: true })).toHaveText('125%')
  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)
  await expect(open).toBeFocused()

  await page.reload()
  await expect(thumbnail).toBeVisible()
  await file.getByRole('button', { name: 'File options' }).click()
  await page.getByRole('menuitem', { name: 'Hide preview' }).click()
  await expect(thumbnail).toHaveCount(0)
  await expect(open).toBeVisible()
  const card = file.locator('[data-page-file-card]')
  await expect(card).toHaveCSS(
    'width',
    await file.evaluate((element) => getComputedStyle(element).width),
  )
  await editor.focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(thumbnail).toBeVisible()
  await file.getByRole('button', { name: 'File options' }).click()
  await page.getByRole('menuitem', { name: 'Hide preview' }).click()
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
  await page.getByRole('menuitem', { name: 'Show preview' }).click()
  await expect(thumbnail).toBeVisible()
  const bounds = (await card.boundingBox())!
  const preview = (await thumbnail.boundingBox())!
  expect(bounds.width).toBeGreaterThan(240)
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(390)
  expect(preview.width).toBeGreaterThan(bounds.width - 4)
  await open.click()
  await expect(viewer).toBeVisible()
  await expect(viewer).toHaveCSS('border-radius', '0px')
  await expect(viewer.getByRole('img', { name: 'PDF page 1' })).toBeVisible()
  await page.keyboard.press('Space')
  await expect(viewer).toHaveCount(0)
})

test('paragraph clicks place a caret and file clicks select a commentable block', async ({
  page,
}) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'File selection', 'file-selection')
  const project = await create<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 10, fact_review_mode: 'auto' },
  )
  const document = await create<{ id: string }>(request, `projects/${project.id}/pages`, {
    title: 'Selection',
    kind: 'doc',
  })
  const { token } = await create<{ token: string }>(request, 'auth/tokens', {
    name: 'Upload test',
    read_only: false,
  })
  const filename = 'selection.pdf'
  const url = `/w/${workspace.slug}/p/${project.slug}/pages/${document.id}`
  await page.goto(url)
  const editor = page.locator('.bn-editor[contenteditable="true"]')
  const paragraph = editor.locator('[data-content-type="paragraph"] .bn-inline-content').first()
  const sentence = 'Click here to place the caret inside this paragraph.'
  await paragraph.click()
  await page.keyboard.insertText(sentence)
  await expect
    .poll(async () => (await request.get(`/api/v1/pages/${document.id}/content`)).text())
    .toContain(sentence)
  await uploadPdf(request, token, document.id, filename)

  const position = await paragraph.evaluate((line) => {
    const range = window.document.createRange()
    range.setStart(line.firstChild!, 12)
    range.collapse(true)
    const caret = range.getBoundingClientRect()
    return { x: caret.x, y: caret.y + caret.height / 2 }
  })
  await page.mouse.click(position.x, position.y)
  await expect
    .poll(() =>
      paragraph.evaluate((line) => {
        const selection = window.getSelection()
        return selection?.isCollapsed && line.contains(selection.anchorNode)
          ? selection.anchorOffset
          : -1
      }),
    )
    .toBe(12)
  await expect(editor.locator('.ProseMirror-selectednode')).toHaveCount(0)

  const card = editor.locator('[data-page-file-card]')
  const file = editor.locator('[data-content-type="file"]')
  const selected = editor.locator('.ProseMirror-selectednode:has([data-page-file-card])')
  const more = card.getByRole('button', { name: 'File options' })
  await more.click()
  await expect(page.getByRole('menuitem', { name: 'Hide preview' })).toBeVisible()
  await expect(editor.locator('.ProseMirror-selectednode')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await card.getByTitle(filename).click()
  await expect(selected).toHaveCount(1)
  await expect(card).toHaveCSS(
    'border-top-color',
    await card.evaluate((el) => {
      const style = el.ownerDocument.createElement('div').style
      style.color = getComputedStyle(el).getPropertyValue('--color-border-control').trim()
      return style.color
    }),
  )
  await expect(page.getByRole('dialog', { name: filename })).toHaveCount(0)
  await page.keyboard.press('Space')
  await expect(page.getByRole('dialog', { name: filename })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(editor).toBeFocused()
  await expect(selected).toHaveCount(1)

  await page.getByRole('button', { name: 'Comment on the selection' }).click()
  const composer = page.getByRole('textbox', { name: 'New comment' })
  await expect(composer).toBeFocused()
  await composer.fill('Check the attached document.')
  await page.getByRole('button', { name: 'Comment', exact: true }).click()
  const blockId =
    (await file.locator('..').getAttribute('data-id')) ??
    (await file.evaluate((element) => element.closest('[data-id]')?.getAttribute('data-id')))
  expect(blockId).toBeTruthy()
  await expect
    .poll(async () => {
      const response = await request.get('/api/v1/comment-threads', {
        params: { target_type: 'page', target_id: document.id },
      })
      return (await response.json()).items?.[0]
    })
    .toMatchObject({ block_id: blockId, anchored: true, detached: false })
})
