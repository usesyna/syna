import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

const reader = {
  name: 'Grace Hopper',
  email: 'grace.news@example.com',
  password: 'correct horse battery staple',
}

// The manager of a channel turns it into one for announcements, with a welcome for who joins.
test('a channel becomes one for announcements and welcomes who joins', async ({
  page,
  browser,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Announcements', 'announcements')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'news' } })
  ).json()
  await page.goto(`/messages/${channel.id}`)
  await page.getByRole('button', { name: 'Details', exact: true }).click()
  await page.getByRole('tab', { name: 'Access' }).click()
  await page.getByRole('switch', { name: 'Only managers post' }).click()
  await expect(page.getByText('Only the managers post now').first()).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-access.png` })
  await page.getByRole('tab', { name: 'About' }).click()
  await page.getByLabel('Welcome message').fill('Read the pinned messages first.')
  await page.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect
    .poll(async () => (await request.get(`/api/v1/conversations/${channel.id}`)).json())
    .toMatchObject({ managers_post: true, welcome: 'Read the pinned messages first.' })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-details.png` })

  // Who joins reads the welcome once, and writes only in threads.
  await addMember(request, browser, workspace.id, reader)
  const context = await signedIn(browser, reader)
  const theirs = await context.newPage()
  const theirProblems = watchConsole(theirs)
  expect((await context.request.post(`/api/v1/conversations/${channel.id}/join`)).ok()).toBe(true)
  await theirs.goto(`/messages/${channel.id}`)
  const welcome = theirs.getByRole('region', { name: 'Welcome to #news' })
  await expect(welcome).toContainText('Read the pinned messages first.')
  await expect(theirs.getByText('Only the managers post in this channel')).toBeVisible()
  await expect(theirs.getByRole('button', { name: 'Send', exact: true })).toHaveCount(0)
  if (process.env.SHOT) await theirs.screenshot({ path: `${process.env.SHOT}-reader.png` })
  await welcome.getByRole('button', { name: 'Got it' }).click()
  await expect(welcome).toHaveCount(0)
  await theirs.reload()
  await expect(theirs.getByText('Only the managers post in this channel')).toBeVisible()
  await expect(welcome).toHaveCount(0)
  await context.close()
  expect([...problems, ...theirProblems]).toEqual([])
})
