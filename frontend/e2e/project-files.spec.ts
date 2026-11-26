import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { screenshot } from './documents'
import { attemptSuffix, createWorkspace, signInAdmin } from './support'

async function post<T>(request: APIRequestContext, path: string, data: object): Promise<T> {
  const response = await request.post(`/api/v1/${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

interface Payload {
  name: string
  mimeType: string
  buffer: Buffer
}

/** One file in one request, as the upload dialog sends them, with the batch it belongs to. */
async function upload(
  request: APIRequestContext,
  projectId: string,
  file: Payload,
  batch: string,
  token?: string,
): Promise<string> {
  const response = await request.post(`/api/v1/projects/${projectId}/files`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    multipart: { files: file, upload_batch_id: batch },
  })
  expect(response.ok(), await response.text()).toBe(true)
  const [stored] = (await response.json()) as { item: { id: string } }[]
  return stored!.item.id
}

const NAMES = [
  'filtro',
  'lista',
  'dettaglio',
  'export',
  'stato',
  'note',
  'storico',
  'stampa',
  'ricerca',
]

test('cleans up the nine screenshots an agent uploaded twice, and inserts a file into a page', async ({
  page,
}, testInfo) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(
    request,
    'Files tab',
    `files-tab${attemptSuffix(testInfo)}`,
  )
  const project = await post<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Orders portal', default_level_rank: 10 },
  )
  const qa = await post<{ id: string }>(request, `projects/${project.id}/pages`, {
    title: 'QA release 2.4',
  })
  await post(request, `projects/${project.id}/pages`, { title: 'Checkout redesign' })
  const { token } = await post<{ token: string }>(request, 'auth/tokens', {
    name: 'Claude Code',
    read_only: false,
  })
  const shots = NAMES.map((name, index) => ({
    name: `fix-0${index + 1}-orders-${name}.png`,
    mimeType: 'image/png',
    buffer: screenshot(index),
  }))

  // The screenshots of a QA pass, shown in its page; then an agent uploads them all again.
  const first = crypto.randomUUID()
  for (const file of shots) {
    const id = await upload(request, project.id, file, first)
    await post(request, `projects/${project.id}/files/${id}/insert`, { page_id: qa.id })
  }
  const again = crypto.randomUUID()
  for (const file of shots) await upload(request, project.id, file, again, token)

  await page.goto(`/w/${workspace.slug}/p/${project.slug}/files`)
  const lenses = page.getByRole('group', { name: 'Lenses' })
  const copies = lenses.getByRole('button', { name: /9 identical copies/ })
  await expect(copies).toBeVisible()
  await expect(page.getByText('18 files')).toBeVisible()
  const ledger = page.getByRole('tree', { name: 'Uploads' })
  await expect(ledger.getByText("Ada Lovelace's agent")).toBeVisible()
  await expect(ledger.getByText('Duplicate upload.')).toBeVisible()

  // The lens keeps the copies; the duplicate upload goes to the trash in one click.
  await copies.click()
  await expect(copies).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText('9 identical copies,')).toBeVisible()
  await ledger.getByRole('button', { name: 'Move the 9 to the trash' }).click()
  await expect(page.getByText('9 files moved to the trash', { exact: true })).toBeVisible()
  await expect(page.getByText('Duplicate upload.')).toHaveCount(0)
  const trashed = (await (
    await request.get(`/api/v1/projects/${project.id}/files?state=trash`)
  ).json()) as { files: { name: string }[] }
  expect(trashed.files).toHaveLength(9)
  // The originals stay, in their page.
  await expect
    .poll(async () => {
      const used = (await (
        await request.get(`/api/v1/projects/${project.id}/files?lens=used`)
      ).json()) as { files: unknown[] }
      return used.files.length
    })
    .toBe(9)

  // Undo brings them back where they were.
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(
    page.getByText('The 9 files are back where they were', { exact: true }),
  ).toBeVisible()
  await expect(page.getByText('Duplicate upload.')).toBeVisible()

  // Every file in the table; Space opens Quick Look, I inserts the file into a page.
  await page.getByRole('button', { name: 'Clear the lens' }).click()
  await page.getByRole('radio', { name: 'All files' }).click()
  const table = page.getByRole('grid', { name: 'Files of the project' })
  await expect(table.getByRole('row')).toHaveCount(19)
  await table.getByText('fix-03-orders-dettaglio.png').first().click()
  await page.keyboard.press(' ')
  const look = page.getByRole('dialog', { name: 'Quick Look: fix-03-orders-dettaglio.png' })
  await expect(look).toBeVisible()
  await page.keyboard.press('ArrowRight')
  await expect(
    page.getByRole('dialog', { name: 'Quick Look: fix-02-orders-lista.png' }),
  ).toBeVisible()
  await page.keyboard.press('i')
  const picker = page.getByRole('dialog', { name: 'Insert «fix-02-orders-lista.png» into a page' })
  await picker.getByRole('option', { name: /Checkout redesign/ }).click()
  await expect(page.getByText('Inserted into «Checkout redesign»', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: /^Quick Look:/ })).toHaveCount(0)
})
