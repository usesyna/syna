import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

const teammate = {
  name: 'Grace Hopper',
  email: 'grace.history@example.com',
  password: 'compiler-history-42',
}

async function post<T>(request: APIRequestContext, path: string, data: unknown): Promise<T> {
  const response = await request.post(`/api/v1${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

test('undo and redo database edits, refuse a concurrent edit, and undo sidebar changes', async ({
  page,
  browser,
}) => {
  test.setTimeout(120_000)
  const request = page.request
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Action history', 'action-history')
  await addMember(request, browser, workspace.id, teammate)
  const other = await signedIn(browser, teammate)
  const project = await post<{ id: string; slug: string }>(
    request,
    `/workspaces/${workspace.id}/projects`,
    {
      name: 'Launch',
      default_level_rank: 10,
      visibility: 'workspace',
    },
  )
  const projectPath = `/w/${workspace.slug}/p/${project.slug}`
  const database = await post<{
    id: string
    properties: { id: string; name: string; config: { options?: { id: string }[] } }[]
  }>(request, `/projects/${project.id}/databases`, {
    title: 'Launch tasks',
    properties: [
      { name: 'Stage', type: 'select', config: { options: [{ name: 'Ready' }, { name: 'Done' }] } },
      { name: 'Notes', type: 'text' },
      { name: 'Due', type: 'date' },
    ],
  })
  const stage = database.properties.find((prop) => prop.name === 'Stage')!
  const notes = database.properties.find((prop) => prop.name === 'Notes')!
  const due = database.properties.find((prop) => prop.name === 'Due')!
  const [ready, done] = stage.config.options!
  const today = new Date()
  const date = (day: number) =>
    new Date(Date.UTC(today.getFullYear(), today.getMonth(), day)).toISOString().slice(0, 10)
  const row = await post<{ id: string }>(request, `/databases/${database.id}/rows`, {
    title: 'Send invitations',
    values: { [stage.id]: ready!.id, [notes.id]: 'Draft', [due.id]: { start: date(10) } },
  })
  const otherCard = await post<{ id: string }>(request, `/databases/${database.id}/rows`, {
    title: 'Review agenda',
    values: { [stage.id]: done!.id },
  })
  const nextCard = await post<{ id: string }>(request, `/databases/${database.id}/rows`, {
    title: 'Prepare materials',
    values: { [stage.id]: ready!.id },
  })
  const view = await post<{ id: string }>(request, `/databases/${database.id}/views`, {
    name: 'Board',
    layout: 'board',
    config: { group_by: stage.id, row_open: 'side' },
  })
  for (const name of ['Calendar', 'Timeline']) {
    await post(request, `/databases/${database.id}/views`, {
      name,
      layout: name.toLowerCase(),
      config: { date_property: due.id },
    })
  }
  const path = `/api/v1/database-rows/${row.id}`
  async function savedRow(id = row.id) {
    const response = await request.get(`/api/v1/database-rows/${id}`)
    return (await response.json()) as {
      position: number
      version: number
      values: Record<string, unknown>
    }
  }
  const originalPosition = (await savedRow()).position
  await page.goto(`${projectPath}/pages/${database.id}?v=${view.id}`)
  const card = page.locator(`[data-card-id="${row.id}"]`)
  await card.focus()
  await page.keyboard.press('Space')
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Space')
  // The keyboard drop restores focus on the next frame.
  await page.evaluate(() => new Promise<number>((done) => requestAnimationFrame(done)))
  // A second card can be dropped while the first save is still on its way.
  await page.locator(`[data-card-id="${otherCard.id}"]`).focus()
  await page.keyboard.press('Space')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('Space')
  const otherStage = async () => (await savedRow(otherCard.id)).values[stage.id]
  await expect.poll(otherStage).toBe(ready!.id)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(otherStage).toBe(done!.id)
  await expect.poll(async () => (await savedRow()).values[stage.id]).toBe(done!.id)
  expect((await savedRow()).position).toBeGreaterThan(originalPosition)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(async () => (await savedRow()).values[stage.id]).toBe(ready!.id)
  await expect(page.locator(`[data-board-column="${ready!.id}"] [data-card-id]`)).toHaveText([
    /Send invitations/,
    /Prepare materials/,
  ])
  expect((await savedRow()).position).toBeLessThan((await savedRow(nextCard.id)).position)
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect.poll(async () => (await savedRow()).values[stage.id]).toBe(done!.id)

  const scheduled = page.getByRole('button', { name: /^Send invitations,/ })
  const savedDate = async () => ((await savedRow()).values[due.id] as { start: string }).start
  for (const [name, day] of [
    ['Calendar', 10],
    ['Timeline', 11],
  ] as const) {
    await page.getByRole('tab', { name, exact: true }).click()
    // The view before has a button of the same name until the next one takes its place.
    await expect(page.locator('#timeline-help')).toHaveCount(name === 'Timeline' ? 1 : 0)
    await scheduled.focus()
    await page.keyboard.press('Alt+ArrowRight')
    await expect.poll(savedDate).toBe(date(day + 1))
    await scheduled.focus()
    await page.keyboard.press('ControlOrMeta+z')
    await expect.poll(savedDate).toBe(date(day))
    await page.keyboard.press('ControlOrMeta+Shift+z')
    await expect.poll(savedDate).toBe(date(day + 1))
  }
  await page.getByRole('tab', { name: 'Board', exact: true }).click()

  await card.click()
  const peek = page.locator('[data-row-peek]')
  const notesField = peek.getByRole('button', { name: /^Notes/ })
  await notesField.click()
  const editor = peek.getByRole('textbox', { name: 'Notes' })
  await editor.fill('Sent')
  await editor.press('ControlOrMeta+z')
  await expect.poll(async () => (await savedRow()).values[stage.id]).toBe(done!.id)
  await editor.fill('Sent')
  await editor.press('Enter')
  await expect.poll(async () => (await savedRow()).values[notes.id]).toBe('Sent')
  await notesField.focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(notesField).toContainText('Draft')
  await page.keyboard.press('Control+y')
  await expect(notesField).toContainText('Sent')

  const concurrent = await other.request.patch(path, {
    data: { base_version: (await savedRow()).version, title: 'Invitations confirmed' },
  })
  expect(concurrent.ok(), await concurrent.text()).toBe(true)
  await notesField.focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(
    page
      .getByRole('region', { name: /Notifications/ })
      .getByText(/This changed since; undo is no longer available/),
  ).toBeVisible()
  expect((await savedRow()).values[notes.id]).toBe('Sent')
  await other.close()

  await post<{ id: string }>(request, `/projects/${project.id}/pages`, {
    title: 'Campaign',
  })
  const child = await post<{ id: string }>(request, `/projects/${project.id}/pages`, {
    title: 'Checklist',
  })
  await page.goto(`${projectPath}/pages/${child.id}`)
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  await sidebar.getByRole('link', { name: 'Checklist' }).focus()
  await sidebar.getByRole('button', { name: 'Actions for Checklist' }).click()
  await page.getByRole('menuitem', { name: 'Move to…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Move “Checklist”' })
  await dialog.getByRole('radio', { name: 'Campaign' }).check()
  await dialog.getByRole('button', { name: 'Move here' }).click()
  const breadcrumb = page.getByRole('navigation', { name: 'Breadcrumb' })
  await expect(breadcrumb.getByRole('link', { name: 'Campaign' })).toBeVisible()
  await expect(page.getByText('“Checklist” moved to Campaign', { exact: true })).toBeVisible()
  await sidebar.getByRole('link', { name: 'Checklist' }).focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(breadcrumb.getByRole('link', { name: 'Campaign' })).toHaveCount(0)
  const savedChild = await request.get(`/api/v1/pages/${child.id}`)
  expect(await savedChild.json()).toMatchObject({ parent_id: null })
  await sidebar.getByRole('link', { name: 'Checklist' }).focus()
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect(breadcrumb.getByRole('link', { name: 'Campaign' })).toBeVisible()

  const inbox = sidebar.getByRole('link', { name: 'Inbox' })
  await inbox.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Hide', exact: true }).click()
  await expect(inbox).toHaveCount(0)
  await page.keyboard.press('ControlOrMeta+z')
  await expect(inbox).toBeVisible()

  const tools = sidebar.getByRole('navigation', { name: 'Main' }).getByRole('link')
  const originalOrder = await tools.allTextContents()
  await inbox.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Move down', exact: true }).click()
  await expect.poll(() => tools.allTextContents()).not.toEqual(originalOrder)
  await inbox.focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(() => tools.allTextContents()).toEqual(originalOrder)
})

test('undo and redo consecutive sidebar reorders, property deletions, and a trashed row edit', async ({
  page,
}) => {
  test.setTimeout(60_000)
  const request = page.request
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Replay history', 'replay-history')
  const project = await post<{ id: string; slug: string }>(
    request,
    `/workspaces/${workspace.id}/projects`,
    { name: 'Sequence', default_level_rank: 10, visibility: 'workspace' },
  )
  const path = `/w/${workspace.slug}/p/${project.slug}/pages`
  const first = await post<{ id: string }>(request, `/projects/${project.id}/pages`, { title: 'A' })
  for (const title of ['B', 'C']) await post(request, `/projects/${project.id}/pages`, { title })
  const database = await post<{ id: string; properties: { id: string; name: string }[] }>(
    request,
    `/projects/${project.id}/databases`,
    {
      title: 'Tasks',
      properties: [
        { name: 'Notes', type: 'text' },
        { name: 'Priority', type: 'number' },
        { name: 'Due', type: 'date' },
      ],
    },
  )
  const notes = database.properties.find((prop) => prop.name === 'Notes')!
  const row = await post<{ id: string }>(request, `/databases/${database.id}/rows`, {
    title: 'Invitation',
    values: { [notes.id]: 'Draft' },
  })

  await page.goto(`${path}/${first.id}`)
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  const pages = sidebar.getByRole('link', { name: /^[ABC]$/ })
  const order = () => pages.allTextContents()
  await expect.poll(order).toEqual(['A', 'B', 'C'])
  const moved = page.getByText('Item moved', { exact: true })
  for (const [name, action, count] of [
    ['A', 'Move down', 1],
    ['C', 'Move up', 2],
  ] as const) {
    await sidebar.getByRole('link', { name, exact: true }).hover()
    const actions = sidebar.getByRole('button', { name: `Actions for ${name}` })
    await expect(actions).toBeVisible()
    await actions.click()
    await page.getByRole('menuitem', { name: action, exact: true }).click()
    await expect(moved).toHaveCount(count)
  }

  const undo = () => page.keyboard.press('ControlOrMeta+z')
  const redo = () => page.keyboard.press('ControlOrMeta+Shift+z')
  await sidebar.getByRole('link', { name: 'A', exact: true }).focus()
  // A step is ignored while the one before it is still being replayed: wait for its toast.
  const undone = page.getByText('Change undone', { exact: true })
  const redone = page.getByText('Change redone', { exact: true })
  await undo()
  await expect(undone).toHaveCount(1)
  await expect.poll(order).toEqual(['B', 'A', 'C'])
  await undo()
  await expect(undone).toHaveCount(2)
  await expect.poll(order).toEqual(['A', 'B', 'C'])
  await redo()
  await expect(redone).toHaveCount(1)
  await expect.poll(order).toEqual(['B', 'A', 'C'])
  await redo()
  await expect(redone).toHaveCount(2)
  await expect.poll(order).toEqual(['B', 'C', 'A'])

  await page.goto(`${path}/${database.id}`)
  const grid = page.locator('[data-database-grid]')
  const column = (name: string) => grid.getByRole('columnheader', { name })
  for (const name of ['Priority', 'Due']) {
    await expect(column(name)).toBeVisible()
    await column(name).getByRole('button', { name, exact: true }).click()
    await page.getByRole('menuitem', { name: 'Delete property' }).press('Enter')
    await expect(page.getByText(`“${name}” deleted`, { exact: true })).toBeVisible()
    await expect(column(name)).toHaveCount(0)
  }
  await grid.focus()
  await undo()
  await expect(column('Due')).toBeVisible()
  await undo()
  await expect(column('Priority')).toBeVisible()
  await redo()
  await expect(column('Priority')).toHaveCount(0)
  await redo()
  await expect(column('Due')).toHaveCount(0)

  const tableRow = grid.locator(`[data-row-id="${row.id}"]`)
  const notesCell = tableRow.locator('[role="gridcell"][data-col="1"]')
  await expect(notesCell).toHaveText('Draft')
  await notesCell.click()
  await page.keyboard.type(' ready')
  await page.keyboard.press('Enter')
  await expect(notesCell).toHaveText('Draft ready')
  await tableRow.hover()
  await tableRow.getByRole('checkbox').click()
  await page
    .getByRole('toolbar', { name: '1 row selected' })
    .getByRole('button', { name: 'Move to trash' })
    .click()
  await expect(page.getByText('“Invitation” moved to the trash', { exact: true })).toBeVisible()
  await expect(tableRow).toHaveCount(0)
  await grid.focus()
  await undo()
  await expect(notesCell).toHaveText('Draft ready')
  await undo()
  await expect(notesCell).toHaveText('Draft')
  await redo()
  await expect(notesCell).toHaveText('Draft ready')
  await redo()
  await expect(tableRow).toHaveCount(0)
})
