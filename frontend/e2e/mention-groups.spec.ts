import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

const designer = {
  name: 'Grace Hopper',
  email: 'grace.groups@example.com',
  password: 'correct horse battery staple',
}

test('an admin makes a group, and mentioning it reaches its people', async ({ page, browser }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Groups', 'mention-groups')
  await addMember(request, browser, workspace.id, designer)
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'launch' } })
  ).json()

  await page.goto('/settings/w/mention-groups/groups')
  await page.getByRole('button', { name: 'New group' }).click()
  const dialog = page.getByRole('dialog', { name: 'New group' })
  await dialog.getByLabel('Name').fill('everyone')
  await dialog.getByRole('option', { name: /Grace Hopper/ }).click()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByRole('alert')).toContainText('reserved')
  await dialog.getByLabel('Name').fill('Design')
  await dialog.getByRole('button', { name: 'Save' }).click()
  const listed = page.getByRole('list', { name: 'Groups' }).getByRole('listitem')
  await expect(listed).toContainText('@design')
  await expect(listed).toContainText('Grace Hopper')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-settings.png` })

  await page.goto(`/messages/${channel.id}`)
  await page.getByRole('textbox', { name: /^Message #launch/ }).click()
  await page.keyboard.type('@desi')
  await page.getByRole('option', { name: /@design/ }).click()
  await page.keyboard.type('please have a look')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-write.png` })
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('log').getByText('@design')).toBeVisible()

  const context = await signedIn(browser, designer)
  const told = await (await context.request.get('/api/v1/notifications')).json()
  expect(told.items.map((item: { kind: string }) => item.kind)).toContain('mention')
  const theirs = await context.newPage()
  await theirs.goto('/settings/w/mention-groups/groups')
  await expect(theirs.getByRole('list', { name: 'Groups' })).toContainText('@design')
  await expect(theirs.getByRole('button', { name: 'New group' })).toHaveCount(0)
  await context.close()
  expect(problems.filter((problem) => !problem.includes('422'))).toEqual([])
})
