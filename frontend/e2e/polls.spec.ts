import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin, watchConsole } from './support'

const voter = {
  name: 'Grace Hopper',
  email: 'grace.polls@example.com',
  password: 'correct horse battery staple',
}

test('a poll is asked, voted by two people live, and closed', async ({ page, browser }) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Polls', 'polls')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'lunch' } })
  ).json()
  await page.goto(`/messages/${channel.id}`)
  await page.getByRole('button', { name: 'New poll' }).click()
  const dialog = page.getByRole('dialog', { name: 'New poll' })
  await dialog.getByRole('textbox', { name: 'Question' }).fill('Where do we eat?')
  await dialog.getByRole('textbox', { name: 'Option 1' }).fill('Pizza')
  await dialog.getByRole('textbox', { name: 'Option 2' }).fill('pizza')
  await expect(dialog.getByRole('button', { name: 'Post' })).toBeDisabled()
  await dialog.getByRole('textbox', { name: 'Option 2' }).fill('Sushi')
  await dialog.getByRole('button', { name: 'Add an option' }).click()
  await dialog.getByRole('textbox', { name: 'Option 3' }).fill('Salad')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-new.png` })
  await dialog.getByRole('button', { name: 'Post' }).click()
  const poll = page.getByRole('radiogroup', { name: 'Where do we eat?' })
  await poll.getByRole('radio', { name: 'Pizza, 0 votes' }).click()
  await expect(poll.getByRole('radio', { name: 'Pizza, 1 vote' })).toBeChecked()

  await addMember(request, browser, workspace.id, voter)
  const context = await signedIn(browser, voter)
  const theirs = await context.newPage()
  await theirs.goto(`/messages/${channel.id}`)
  await theirs.getByRole('radio', { name: 'Sushi, 0 votes' }).click()
  // The other vote arrives without a reload.
  await expect(poll.getByRole('radio', { name: 'Sushi, 1 vote' })).toBeVisible()
  await poll.getByRole('radio', { name: 'Sushi, 1 vote' }).click()
  await expect(poll.getByRole('radio', { name: 'Sushi, 2 votes' })).toBeChecked()
  await expect(poll.getByRole('radio', { name: 'Pizza, 0 votes' })).not.toBeChecked()
  await expect(page.getByText('2 people voted')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-voted.png` })
  await expect(theirs.getByRole('button', { name: 'Close the poll' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Close the poll' }).click()
  await expect(theirs.getByText('2 people voted · Closed')).toBeVisible()
  await expect(theirs.getByRole('radio', { name: 'Salad, 0 votes' })).toBeDisabled()
  await context.close()
  expect(problems).toEqual([])
})
