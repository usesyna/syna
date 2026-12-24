import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'

const credentials = { email: 'ada@example.com', password: 'analytical-engine' }
const api = '/api/v1'

type View = { id: string; filter_revision: number }
type Database = {
  id: string
  schema_version: number
  views: View[]
  properties: { id: string; name: string }[]
}
let projectId: string
let projectPath: string

async function json<T>(
  request: APIRequestContext,
  method: 'get' | 'post' | 'patch',
  path: string,
  data?: unknown,
): Promise<T> {
  const response = await request[method](api + path, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return (await response.json()) as T
}

async function database(page: Page, body: Record<string, unknown> = {}) {
  const created = await json<Database>(page.request, 'post', `/projects/${projectId}/databases`, {
    title: 'Work',
    ...body,
  })
  return { ...created, base: `/databases/${created.id}`, url: `${projectPath}/pages/${created.id}` }
}

function rows(page: Page) {
  return page.locator('[data-database-grid] [role=row][data-row-id]')
}

test.beforeEach(async ({ page }, info) => {
  const instance = await json<{ setup_required: boolean }>(page.request, 'get', '/instance')
  if (instance.setup_required) {
    await json(page.request, 'post', '/auth/setup', {
      ...credentials,
      name: 'Ada Lovelace',
      setup_token: 'e2e-setup-token',
    })
  } else {
    await json(page.request, 'post', '/auth/login', credentials)
  }
  const workspace = await json<{ id: string; slug: string }>(page.request, 'post', '/workspaces', {
    name: info.title,
  })
  const project = await json<{ id: string; slug: string }>(
    page.request,
    'post',
    `/workspaces/${workspace.id}/projects`,
    { name: 'Launch', visibility: 'workspace', default_level_rank: 0, fact_review_mode: 'auto' },
  )
  projectId = project.id
  projectPath = `/w/${workspace.slug}/p/${project.slug}`
})

test('legacy filters require review and editing pauses while saving', async ({ page }) => {
  const db = await database(page)
  for (const title of ['Plan the launch', 'Invite the team']) {
    await json(page.request, 'post', `${db.base}/rows`, { title })
  }
  const filter = { property: 'title', operator: 'contains', value: 'Plan' }
  const legacy = Buffer.from(JSON.stringify({ filter })).toString('base64url')
  await page.goto(`${db.url}?a=${legacy}`)
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('Plan the launch')

  const save = page.getByRole('button', { name: 'Save for everyone' })
  const openFilter = page.getByRole('button', { name: 'Filter 1', exact: true })
  await expect(save).toBeDisabled()
  await openFilter.click()
  await expect(page.getByRole('textbox', { name: 'Value' })).toHaveValue('Plan')
  await page.getByRole('button', { name: 'Confirm this filter' }).click()
  await expect(save).toBeEnabled()

  const patch = `**/database-views/${db.views[0]!.id}`
  let release!: () => void
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(patch, async (route) => {
    const response = await route.fetch()
    await pending
    await route.fulfill({ response })
  })
  const submitted = page.waitForRequest(
    (request) => request.method() === 'PATCH' && request.url().endsWith(db.views[0]!.id),
  )
  try {
    await save.click()
    expect((await submitted).postDataJSON()).toMatchObject({
      schema_version: db.schema_version,
      filter_revision: db.views[0]!.filter_revision,
    })
    await expect(openFilter).toBeDisabled()
    // The panel of the filter, with a button of the same name, closes with a short fade.
    await expect(page.getByRole('textbox', { name: 'Value' })).toBeHidden()
    await expect(page.getByRole('button', { name: 'Remove all filters' })).toBeDisabled()
    await expect(save).toBeDisabled()
  } finally {
    release()
  }
  await expect(page).not.toHaveURL(/[?&]a=/)
  await expect(openFilter).toBeEnabled()
  await expect(rows(page)).toHaveCount(1)
})

test('suspended views copy and restore, then refresh after another session repairs the filter', async ({
  page,
  browser,
}) => {
  const db = await database(page, { properties: [{ name: 'Ready', type: 'text' }] })
  const property = db.properties.find((item) => item.name === 'Ready')!.id
  for (const [title, value] of [
    ['Work ready', 'true'],
    ['Work pending', 'false'],
  ] as const) {
    await json(page.request, 'post', `${db.base}/rows`, { title, values: { [property]: value } })
  }
  const view = await json<View>(page.request, 'post', `${db.base}/views`, {
    name: 'Ready work',
    config: { filter: { property, operator: 'equals', value: 'true' } },
  })
  await json(page.request, 'post', `${db.base}/properties/${property}/convert`, {
    type: 'checkbox',
  })
  await page.goto(`${db.url}?v=${view.id}`)
  const repair = page.getByRole('button', { name: 'Repair filter' })
  const original = page.getByRole('tab', { name: 'Ready work', exact: true })
  await expect(repair).toBeVisible()
  await original.click()
  await page.getByRole('menuitem', { name: 'Duplicate', exact: true }).click()
  await expect(page.getByRole('tab', { name: 'Ready work copy' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await expect(repair).toBeVisible()
  await repair.click()
  await page.getByRole('combobox', { name: 'Condition' }).selectOption('equals')
  await expect(page.getByRole('combobox', { name: 'Value' })).toHaveValue('true')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Save for everyone' })).toBeEnabled()
  await page.getByRole('button', { name: 'Save for everyone' }).click()
  await expect(repair).toHaveCount(0)

  await original.click()
  await expect(original).toHaveAttribute('aria-selected', 'true')
  await original.click()
  await page.getByRole('menuitem', { name: 'Delete view' }).click()
  await expect(original).toHaveCount(0)
  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(original).toHaveAttribute('aria-selected', 'true')
  await expect(repair).toBeVisible()

  const other = await browser.newContext()
  try {
    await json(other.request, 'post', '/auth/login', credentials)
    const current = await json<Database>(other.request, 'get', db.base)
    await json(other.request, 'patch', `/database-views/${view.id}`, {
      config: { filter: { property, operator: 'equals', value: true } },
      schema_version: current.schema_version,
      filter_revision: current.views.find((item) => item.id === view.id)!.filter_revision,
    })

    await page.route(`**${db.base}/query`, (route) => route.continue())
    const searched = page.waitForRequest(
      (request) =>
        request.url().endsWith(`${db.base}/query`) && request.postDataJSON()?.search === 'Work',
    )
    await expect(repair).toBeVisible()
    await page.getByRole('button', { name: 'Search in this view' }).click()
    await page.getByRole('searchbox', { name: 'Search in this view' }).fill('Work')
    const body = (await searched).postDataJSON()
    expect(body).toMatchObject({ view_id: view.id })
    expect(body).not.toHaveProperty('filter')
    expect(body).not.toHaveProperty('filter_mode', 'replace')
    await expect(repair).toHaveCount(0)
    await expect(rows(page)).toHaveCount(1)
    await expect(rows(page).first()).toContainText('Work ready')
  } finally {
    await other.close()
  }
})

test('browser back closes the drill-down when it returns to another chart', async ({ page }) => {
  const db = await database(page, {
    properties: [{ name: 'Stage', type: 'select', config: { options: [{ name: 'Open' }] } }],
  })
  const axis = db.properties.find((item) => item.name === 'Stage')!.id
  await json(page.request, 'post', `${db.base}/rows`, { title: 'Work', values: { [axis]: 'Open' } })
  const charts = []
  for (const name of ['Chart A', 'Chart B']) {
    charts.push(
      await json<View>(page.request, 'post', `${db.base}/views`, {
        name,
        layout: 'chart',
        config: { chart: { type: 'bar', axis } },
      }),
    )
  }
  await page.goto(`${db.url}?v=${charts[0]!.id}`)
  await page.getByRole('tab', { name: 'Chart B' }).click()
  await expect(page.getByRole('tab', { name: 'Chart B' })).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: 'Open · 1' }).click()
  const drillDown = page.getByRole('dialog', { name: 'Open rows' })
  await expect(drillDown.getByRole('button', { name: 'Work' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('tab', { name: 'Chart A' })).toHaveAttribute('aria-selected', 'true')
  await expect(drillDown).toHaveCount(0)
})
