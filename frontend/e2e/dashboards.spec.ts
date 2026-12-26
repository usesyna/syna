import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

// A page that lays out numbers and charts of two databases, with one filter for both.
async function database(
  request: APIRequestContext,
  projectId: string,
  title: string,
  dated: string,
  rows: { title: string; day: string; mine: boolean }[],
  me: string,
) {
  const made = await (
    await request.post(`/api/v1/projects/${projectId}/databases`, { data: { title } })
  ).json()
  const url = `/api/v1/databases/${made.id}`
  const add = async (data: object) =>
    ((await (await request.post(`${url}/properties`, { data })).json()) as { id: string }).id
  const date = await add({ name: dated, type: 'date' })
  const owner = await add({ name: 'Owner', type: 'person' })
  const stage = await add({
    name: 'Stage',
    type: 'select',
    config: { options: [{ name: 'New' }, { name: 'Won' }] },
  })
  for (const [index, row] of rows.entries()) {
    const response = await request.post(`${url}/rows`, {
      data: {
        title: row.title,
        values: {
          [date]: { start: row.day },
          [owner]: row.mine ? [me] : [],
          [stage]: index % 2 ? 'Won' : 'New',
        },
      },
    })
    expect(response.ok(), await response.text()).toBe(true)
  }
  return made.id as string
}

async function fill(page: Page, slot: number, title: string, choice: string) {
  await page.getByRole('button', { name: 'Choose a number, a chart or a view' }).nth(slot).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: new RegExp(`^${title}`) }).click()
  await dialog.getByRole('button', { name: choice }).click()
  await expect(dialog).toHaveCount(0)
}

test('one filter narrows the numbers and charts of a dashboard', async ({ page }) => {
  test.setTimeout(120_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Sales team', 'sales-team')
  const answer = await (await request.get('/api/v1/auth/me')).json()
  const me = (answer.user ?? answer).id as string
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const day = (offset: number) =>
    new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10)
  await database(
    request,
    projects[0].id,
    'Deals',
    'Closes',
    [
      { title: 'Acme', day: day(-1), mine: true },
      { title: 'Globex', day: day(-2), mine: false },
      { title: 'Initech', day: day(-400), mine: true },
    ],
    me,
  )
  await database(
    request,
    projects[0].id,
    'Tickets',
    'Opened',
    [
      { title: 'Sign in fails', day: day(-1), mine: true },
      { title: 'Slow search', day: day(-300), mine: true },
    ],
    me,
  )
  const home = await (
    await request.post(`/api/v1/projects/${projects[0].id}/pages`, {
      data: { title: 'How we are doing', kind: 'doc' },
    })
  ).json()

  await page.goto(`/w/sales-team/p/${projects[0].slug}/pages/${home.id}`)
  const editor = page.locator('.bn-editor')
  await expect(editor).toHaveAttribute('contenteditable', 'true')
  await editor.locator('.bn-inline-content').last().click()
  await page.keyboard.type('/dashboard')
  await page.getByRole('option', { name: /^Dashboard/ }).click()
  await expect(page.getByRole('button', { name: /^Choose a number/ })).toHaveCount(5)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-empty.png` })
  await fill(page, 0, 'Deals', 'New number for this page')
  await fill(page, 0, 'Tickets', 'New number for this page')
  await fill(page, 1, 'Deals', 'New chart for this page')
  await fill(page, 1, 'Tickets', 'New view for this page')

  const embeds = page.locator('[data-embed="database"]')
  await expect(embeds).toHaveCount(4)
  const deals = embeds.nth(0)
  const tickets = embeds.nth(1)
  await expect(deals.getByText('3', { exact: true })).toBeVisible()
  await expect(tickets.getByText('2', { exact: true })).toBeVisible()

  const filter = page.getByRole('group', { name: 'Filter for the databases in this page' })
  await filter.getByLabel('Dates').selectOption({ label: 'The past 30 days' })
  await expect(deals.getByText('2', { exact: true })).toBeVisible()
  await expect(tickets.getByText('1', { exact: true })).toBeVisible()
  await expect(deals).toContainText('Filtered by the page on Closes')
  await expect(embeds.last()).not.toContainText('Slow search')
  await filter.getByLabel('Person').selectOption({ label: 'Me' })
  await expect(deals.getByText('1', { exact: true })).toBeVisible()
  await filter.getByRole('button', { name: 'Save for everyone' }).click()
  await expect(filter.getByRole('button', { name: 'Reset' })).toHaveCount(0)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-light.png` })

  // However narrow the columns are, what they hold fits: they never scroll sideways.
  for (const width of [1280, 1000, 780]) {
    await page.setViewportSize({ width, height: 800 })
    await expect
      .poll(() =>
        page
          .locator('.bn-block-column')
          .evaluateAll((columns) =>
            columns.map((column) => Math.max(0, column.scrollWidth - column.clientWidth - 1)),
          ),
      )
      .toEqual([0, 0, 0, 0, 0])
  }
  await page.setViewportSize({ width: 1280, height: 720 })

  await page.waitForTimeout(1500)
  await page.reload()
  await expect(filter.getByLabel('Dates')).toHaveValue('past_30_days')
  await expect(filter.getByLabel('Person')).toHaveValue('me')
  await expect(deals.getByText('1', { exact: true })).toBeVisible()
  // A choice of one reader stays theirs until it is saved.
  await filter.getByLabel('Person').selectOption({ label: 'Anyone' })
  await expect(deals.getByText('2', { exact: true })).toBeVisible()
  if (process.env.SHOT) {
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${process.env.SHOT}-dark.png` })
    await page.setViewportSize({ width: 360, height: 740 })
    await page.waitForTimeout(800)
    await page.screenshot({ path: `${process.env.SHOT}-phone.png` })
  }
  await page.reload()
  await expect(deals.getByText('1', { exact: true })).toBeVisible()
  // The place left empty still waits for a view.
  await expect(page.getByRole('button', { name: /^Choose a number/ })).toHaveCount(1)
  // The shared document says this once of a page that does not start with text.
  const known = 'TextSelection endpoint not pointing into a node with inline content'
  expect(problems.filter((problem) => !problem.includes(known))).toEqual([])
})
