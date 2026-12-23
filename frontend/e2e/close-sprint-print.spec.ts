import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a sprint closes with its open tasks moved, its page prints alone and shows its visits', async ({
  page,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Sprints', 'close-sprint')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const post = async (path: string, data: object) =>
    (await request.post(`/api/v1${path}`, { data })).json()
  const database = (title: string) => post(`/projects/${projects[0].id}/databases`, { title })
  const sprints = await database('Sprints')
  const tasks = await database('Tasks')
  await post(`/databases/${sprints.id}/properties`, { name: 'Phase', type: 'status' })
  await post(`/databases/${tasks.id}/properties`, { name: 'Status', type: 'status' })
  const link = await post(`/databases/${tasks.id}/properties`, {
    name: 'Sprint',
    type: 'relation',
    config: { database_id: sprints.id },
  })
  const sprint = await post(`/databases/${sprints.id}/rows`, { title: 'Sprint 12' })
  await post(`/databases/${tasks.id}/rows`, {
    title: 'Write the brief',
    values: { [link.id]: [sprint.id] },
  })

  await page.goto(`/w/close-sprint/p/${projects[0].slug}/pages/${sprint.id}`)
  await expect(page.getByText('Sprint 12').first()).toBeVisible()
  await page.emulateMedia({ media: 'print' })
  await expect(page.getByRole('button', { name: 'Page actions' })).toBeHidden()
  await expect(page.getByRole('complementary')).toHaveCount(0)
  if (process.env.SHOT) {
    await page.screenshot({ path: `${process.env.SHOT}-print.png`, fullPage: true })
    await page.pdf({ path: `${process.env.SHOT}-print.pdf` })
  }
  await page.emulateMedia({ media: 'screen' })

  await page.getByRole('button', { name: 'Page actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Print or save as PDF' })).toBeVisible()
  await page.getByRole('menuitem', { name: 'Close and move to the next' }).click()
  const dialog = page.getByRole('dialog', { name: 'Close “Sprint 12”?' })
  await expect(dialog).toContainText('1 open task moves')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-dialog.png` })
  await dialog.getByRole('button', { name: 'Close and move' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('1 task moved.').first()).toBeVisible()
  await page.getByRole('button', { name: 'Page actions' }).click()
  await page.getByRole('menuitem', { name: 'Who has seen it' }).click()
  const visits = page.getByRole('dialog', { name: 'Who has seen it' })
  await expect(visits).toContainText('1 person, 1 visit')
  await expect(visits.getByRole('listitem')).toContainText('Ada Lovelace')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-visits.png` })
  expect(problems).toEqual([])
})
