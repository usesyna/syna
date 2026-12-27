import { expect, test } from '@playwright/test'
import type { BrowserContext } from '@playwright/test'
import { addMember, createWorkspace, fillSignIn, signedIn, signInAdmin } from './support'
import type { Person } from './support'

// Links that name only an id, as they arrive from a message or a ticket.
test.describe.configure({ mode: 'serial' })

const eli: Person = {
  name: 'Eli Outsider',
  email: 'eli@example.com',
  password: 'outside-looking-1',
}

let admin: BrowserContext
let workspaceId: string
let pageId: string
let memoryId: string

test.beforeAll(async ({ browser }) => {
  admin = await browser.newContext()
  await signInAdmin(admin.request)
  const workspace = await createWorkspace(admin.request, 'Links Lab', 'links-lab')
  workspaceId = workspace.id
  const projects = await (
    await admin.request.get(`/api/v1/workspaces/${workspaceId}/projects`)
  ).json()
  const projectId = projects[0].id as string
  const created = await admin.request.post(`/api/v1/projects/${projectId}/pages`, {
    data: { title: 'Runbook', kind: 'doc', level_rank: 0 },
  })
  expect(created.ok()).toBe(true)
  pageId = (await created.json()).id
  const note = await admin.request.post('/api/v1/memory/items', {
    data: {
      kind: 'note',
      project_id: projectId,
      title: 'Payroll cut-off',
      body: 'Payroll closes on the 25th.',
      level_rank: 10,
    },
  })
  expect(note.ok()).toBe(true)
  memoryId = (await note.json()).id
  // Eli belongs to another workspace, so none of this is his.
  const other = await createWorkspace(admin.request, 'Elsewhere', 'elsewhere')
  await addMember(admin.request, browser, other.id, eli, 'viewer')
})

test.afterAll(async () => {
  await admin?.close()
})

test('a page link asks for sign-in first, then opens the page under its workspace and project', async ({
  browser,
}) => {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto(`/pages/${pageId}`)
  await expect(page).toHaveURL(new RegExp(`/login\\?next=%2Fpages%2F${pageId}$`))
  await fillSignIn(page, { email: 'ada@example.com', password: 'analytical-engine' })
  await expect(page).toHaveURL(new RegExp(`/w/links-lab/p/general/pages/${pageId}$`))
  await expect(page.getByRole('textbox', { name: /title/i })).toHaveValue('Runbook')
  await context.close()
})

test('a memory link opens the memory in its workspace', async () => {
  const page = await admin.newPage()
  await page.goto(`/memory/${memoryId}`)
  await expect(page).toHaveURL(new RegExp(`/w/links-lab/memories/${memoryId}$`))
  await expect(page.getByRole('heading', { name: 'Payroll cut-off' })).toBeVisible()
  await page.close()
})

test('a link to something that does not exist, or that is not yours, says so', async ({
  browser,
}) => {
  const page = await admin.newPage()
  await page.goto('/pages/00000000-0000-4000-8000-000000000000')
  await expect(
    page.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
  ).toBeVisible()
  await page.goto('/memory/not-an-id')
  await expect(
    page.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
  ).toBeVisible()
  await page.close()

  // The same answer for a page Eli cannot read: nothing reveals that it exists.
  const outsider = await signedIn(browser, eli)
  const eliPage = await outsider.newPage()
  await eliPage.goto(`/pages/${pageId}`)
  await expect(eliPage).toHaveURL(new RegExp(`/pages/${pageId}$`))
  await expect(
    eliPage.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
  ).toBeVisible()
  await eliPage.goto(`/memory/${memoryId}`)
  await expect(
    eliPage.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
  ).toBeVisible()
  await outsider.close()
})
