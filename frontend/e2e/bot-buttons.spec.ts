import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a button under a message of a bot is pressed once and shows who answered', async ({
  page,
  playwright,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Approvals', 'approvals')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'deploys' } })
  ).json()
  const bot = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/bots`, { data: { name: 'Deploy bot' } })
  ).json()
  const { token } = await (
    await request.post(`/api/v1/bots/${bot.id}/tokens`, { data: { name: 'ci' } })
  ).json()
  await request.put(`/api/v1/conversations/${channel.id}/bots/${bot.id}`)
  const robot = await playwright.request.newContext({
    baseURL: test.info().project.use.baseURL,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
  })
  await page.goto(`/messages/${channel.id}`)
  const posted = await robot.post(`/api/v1/conversations/${channel.id}/messages`, {
    data: {
      body: 'Version 7 is ready. Shall I publish it?',
      buttons: [
        { id: 'approve', label: 'Approve', style: 'primary' },
        { id: 'reject', label: 'Reject' },
      ],
    },
  })
  expect(posted.status()).toBe(201)
  const answers = page.getByRole('group', { name: 'Answer' })
  await expect(answers.getByRole('button', { name: 'Reject' })).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-asked.png` })
  await answers.getByRole('button', { name: 'Approve' }).click()
  await expect(answers).toHaveCount(0)
  await expect(page.getByText('ApproveYou')).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-answered.png` })
  await robot.dispose()
  expect(problems).toEqual([])
})
