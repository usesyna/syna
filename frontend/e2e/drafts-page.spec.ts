import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

const omar = {
  name: 'Omar Said',
  email: 'omar.drafts@example.com',
  password: 'correct horse battery staple',
}

test('drafts are gathered in one place, opened where they were written and thrown away', async ({
  page,
}) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Gathered', 'gathered')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const ids: Record<string, string> = {}
  for (const name of ['plans', 'budget'])
    ids[name] = (
      await (
        await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name } })
      ).json()
    ).id
  for (const [name, text] of [
    ['plans', 'Half a plan'],
    ['budget', 'Half a budget'],
  ] as const) {
    await page.goto(`/messages/${ids[name]}`)
    await page.getByRole('textbox', { name: new RegExp(`Message #${name}`) }).click()
    const kept = page.waitForRequest(
      (sent) => sent.url().endsWith('/me/drafts') && sent.method() === 'PUT',
    )
    await page.keyboard.type(text)
    await kept
  }
  await page.goto('/w/gathered')
  await page.getByRole('button', { name: /Switch workspace/ }).click()
  await page.getByRole('menuitemradio', { name: 'Only Gathered' }).click()
  await page.getByRole('link', { name: 'Drafts & scheduled' }).first().click()
  const rows = page.getByRole('main').getByRole('listitem')
  await expect(rows).toHaveCount(2)
  await expect(rows.first()).toContainText('Half a budget')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-list.png` })
  await rows.first().getByRole('button', { name: 'Delete' }).click()
  await expect(rows).toHaveCount(1)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(rows).toHaveCount(2)
  await rows.filter({ hasText: 'Half a plan' }).getByRole('link', { name: 'Keep writing' }).click()
  await expect(page.getByRole('textbox', { name: /Message #plans/ })).toHaveText('Half a plan')
})

test('a direct conversation shows what time it is for the other person', async ({
  page,
  browser,
}) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Zones', 'zones')
  await addMember(request, browser, workspace.id, omar)
  const theirs = await signedIn(browser, omar)
  const me = await (
    await theirs.request.patch('/api/v1/auth/me', { data: { time_zone: 'Pacific/Auckland' } })
  ).json()
  await theirs.close()
  const direct = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/direct-conversations`, {
      data: { user_ids: [me.user.id] },
    })
  ).json()
  await page.goto(`/messages/${direct.id}`)
  await expect(page.getByText(/^Omar Said's local time: /)).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-zone.png` })
})
