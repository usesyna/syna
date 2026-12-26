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

  await page.goto('/settings/w/mention-groups/calls?open=ws.groups')
  await page.getByRole('button', { name: 'Create a group' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create a group' })
  await dialog.getByLabel('What you call it').fill('everyone')
  await dialog.getByRole('option', { name: /Grace Hopper/ }).click()
  await dialog.getByRole('button', { name: 'Create a group' }).click()
  await expect(dialog.getByRole('alert')).toContainText('reserved')
  await dialog.getByLabel('What you call it').fill('Design')
  await dialog.getByRole('button', { name: 'Create a group' }).click()
  const listed = page.locator('[data-line="ws.groups"]').getByRole('listitem')
  await expect(listed).toContainText('@design')
  await expect(listed).toContainText('Grace Hopper')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-settings.png` })

  // Groups that arrive after the first letters still find their place in the menu.
  await page.route('**/mention-groups', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 2_000))
    await route.continue()
  })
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
  await theirs.goto('/settings/w/mention-groups/calls?open=ws.groups')
  await expect(theirs.locator('[data-line="ws.groups"]').getByRole('list')).toContainText('@design')
  await expect(theirs.getByRole('button', { name: 'Create a group' })).toHaveCount(0)
  await context.close()
  expect(problems.filter((problem) => !problem.includes('422'))).toEqual([])
})
