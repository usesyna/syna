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

/** Every block of a stored page, in order, with the first node it holds. */
interface Node {
  type?: string
  attrs?: Record<string, unknown>
  content?: Node[]
}
function blocks(node: Node): Node[] {
  const inner = (node.content ?? []).flatMap(blocks)
  return node.type === 'blockContainer' ? [node, ...inner] : inner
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
  const checkout = await post<{ id: string }>(request, `projects/${project.id}/pages`, {
    title: 'Checkout redesign',
  })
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
  const copyIds: string[] = []
  for (const file of shots) copyIds.push(await upload(request, project.id, file, again, token))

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
  // Until the lens has its own list, the previous one stays on screen and nothing acts on it.
  await expect(page.locator('[aria-busy="true"]', { has: ledger })).toHaveCount(0)
  await ledger.getByRole('button', { name: 'Move the 9 to the trash' }).click()
  await expect(page.getByText('9 files moved to the trash', { exact: true })).toBeVisible()
  await expect(page.getByText('Duplicate upload.')).toHaveCount(0)
  const trashed = (await (
    await request.get(`/api/v1/projects/${project.id}/files?state=trash`)
  ).json()) as { files: { id: string }[] }
  // Exactly the agent's copies, none of the originals.
  expect(trashed.files.map((file) => file.id).sort()).toEqual([...copyIds].sort())
  // The originals stay, in their page.
  await expect
    .poll(async () => {
      const used = (await (
        await request.get(`/api/v1/projects/${project.id}/files?lens=used`)
      ).json()) as { files: unknown[] }
      return used.files.length
    })
    .toBe(9)
  // The page keeps showing its nine screenshots.
  const qaPage = await page.context().newPage()
  await qaPage.goto(`/w/${workspace.slug}/p/${project.slug}/pages/${qa.id}`)
  await expect
    .poll(() =>
      qaPage.evaluate(
        () =>
          [...document.querySelectorAll<HTMLImageElement>('img[src*="/attachments/"]')].filter(
            (image) => image.complete && image.naturalWidth > 0,
          ).length,
      ),
    )
    .toBe(9)
  await qaPage.close()

  // Undo brings them back where they were; its toast may be gone by now, ⌘Z stays.
  await page.bringToFront()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(
    page.getByText('The 9 files are back where they were', { exact: true }),
  ).toBeVisible()
  await expect(page.getByText('Duplicate upload.')).toBeVisible()

  // Every file in the table; Space opens Quick Look, I inserts the file into a page.
  await page.getByRole('button', { name: 'Clear the lens' }).click()
  await expect(page.getByText('9 identical copies,')).toHaveCount(0)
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
  const looked = page.url().split('/').at(-1)!.split('?')[0]!
  await page.keyboard.press('i')
  const picker = page.getByRole('dialog', { name: 'Insert «fix-02-orders-lista.png» into a page' })
  await picker.getByRole('option', { name: /Checkout redesign/ }).click()
  await expect(page.getByText('Inserted into «Checkout redesign»', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: /^Quick Look:/ })).toHaveCount(0)

  // The page ends with a block showing that very file.
  const file = (await (
    await request.get(`/api/v1/projects/${project.id}/files/${looked}`)
  ).json()) as { attachment_id: string }
  const content = (await (await request.get(`/api/v1/pages/${checkout.id}/content`)).json()) as {
    content: Node
  }
  const last = blocks(content.content).at(-1)?.content?.[0]
  expect(last?.type).toBe('image')
  expect(last?.attrs?.url).toBe(`/api/v1/attachments/${file.attachment_id}/content`)
})

test('lists files past the first hundred, and opens one full screen on a phone', async ({
  page,
}, testInfo) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(
    request,
    'Files table',
    `files-table${attemptSuffix(testInfo)}`,
  )
  const project = await post<{ id: string; slug: string }>(
    request,
    `workspaces/${workspace.id}/projects`,
    { name: 'Field notes', default_level_rank: 10 },
  )
  // More than one page of the table: it asks for the next as its end comes into view.
  const batch = crypto.randomUUID()
  const names = Array.from(
    { length: 104 },
    (_, index) => `note-${String(index + 1).padStart(3, '0')}.txt`,
  )
  for (const name of names) {
    await upload(
      request,
      project.id,
      { name, mimeType: 'text/plain', buffer: Buffer.from(`Field note ${name}`) },
      batch,
    )
  }

  await page.goto(`/w/${workspace.slug}/p/${project.slug}/files?view=all&sort=name&order=asc`)
  const table = page.getByRole('grid', { name: 'Files of the project' })
  await expect(table.getByText('note-001.txt')).toBeVisible()
  await expect(page.getByText(/The first 100 files/)).toBeVisible()
  await table.getByText('note-001.txt').hover()
  for (let turn = 0; turn < 20; turn += 1) {
    if (await table.getByText('note-104.txt').isVisible()) break
    await page.mouse.wheel(0, 2000)
    await page.waitForTimeout(100)
  }
  await expect(table.getByText('note-104.txt')).toBeVisible()
  await expect(table).toHaveAttribute('aria-rowcount', '105')
  await expect(page.getByText('104 files', { exact: false }).last()).toBeVisible()

  // A phone: a tapped file opens over the whole screen, and the keyboard is in it.
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(`/w/${workspace.slug}/p/${project.slug}/files?view=all&sort=name&order=asc`)
  await page.getByRole('grid', { name: 'Files of the project' }).getByText('note-002.txt').click()
  const look = page.getByRole('dialog', { name: 'Quick Look: note-002.txt' })
  await expect(look).toBeVisible()
  await expect(look).toBeFocused()
  // Once it has popped in, it covers the screen edge to edge.
  await expect
    .poll(async () => {
      const box = (await look.boundingBox())!
      return [box.x, box.y, box.width, box.height].map(Math.round)
    })
    .toEqual([0, 0, 390, 844])
  await page.keyboard.press('Escape')
  await expect(look).toHaveCount(0)
  await expect(page.getByRole('grid', { name: 'Files of the project' })).toBeFocused()
})
