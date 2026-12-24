import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

test('a card dragged to another lane takes the values of the lane and of the column', async ({
  page,
}) => {
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Lanes', 'lanes')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Jobs' } })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  const add = async (name: string, options: string[]) => {
    const made = await request.post(`${url}/properties`, {
      data: { name, type: 'select', config: { options: options.map((o) => ({ name: o })) } },
    })
    expect(made.ok(), await made.text()).toBe(true)
    const { properties } = await (await request.get(url)).json()
    return properties.find((prop: { name: string }) => prop.name === name)
  }
  const stage = await add('Stage', ['Open', 'Closed'])
  const team = await add('Team', ['North', 'South'])
  const option = (prop: typeof stage, name: string) =>
    prop.config.options.find((item: { name: string }) => item.name === name).id
  const ids: Record<string, string> = {}
  for (const [title, at, of] of [
    ['Paint the wall', 'Open', 'North'],
    ['Order the tiles', 'Open', 'North'],
    ['Fix the door', 'Closed', 'South'],
  ]) {
    const made = await request.post(`${url}/rows`, {
      data: { title, values: { [stage.id]: option(stage, at!), [team.id]: option(team, of!) } },
    })
    expect(made.ok(), await made.text()).toBe(true)
    ids[title!] = (await made.json()).id
  }
  const view = await request.post(`${url}/views`, {
    data: {
      name: 'By team',
      layout: 'board',
      config: { group_by: stage.id, subgroup_by: team.id },
    },
  })
  expect(view.ok(), await view.text()).toBe(true)
  await page.goto(`/w/lanes/p/${projects[0].slug}/pages/${database.id}`)
  await page.getByRole('tab', { name: 'By team' }).click()

  const north = page.getByRole('region', { name: 'Lane North' })
  const south = page.getByRole('region', { name: 'Lane South' })
  const card = north.getByRole('button', { name: /Paint the wall/ })
  const door = south.getByRole('button', { name: /Fix the door/ })
  const from = (await card.boundingBox())!
  const to = (await door.boundingBox())!
  await page.mouse.move(from.x + 40, from.y + from.height - 6)
  await page.mouse.down()
  await page.mouse.move(from.x + 60, from.y + from.height + 10, { steps: 4 })
  await page.mouse.move(to.x + 50, to.y + 4, { steps: 12 })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-drag.png` })
  await page.mouse.up()

  await expect(south.getByRole('button', { name: /Paint the wall/ })).toBeVisible()
  await expect(north.getByRole('button', { name: /Paint the wall/ })).toHaveCount(0)
  await expect
    .poll(async () => {
      const row = await (await request.get(`/api/v1/database-rows/${ids['Paint the wall']}`)).json()
      return [row.values[stage.id], row.values[team.id]]
    })
    .toEqual([option(stage, 'Closed'), option(team, 'South')])
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-after.png` })

  // Within its own lane a card still moves as before.
  const tiles = (await north.getByRole('button', { name: /Order the tiles/ }).boundingBox())!
  const closed = (await north
    .locator(`[data-board-column="${option(stage, 'Closed')}"]`)
    .boundingBox())!
  await page.mouse.move(tiles.x + 40, tiles.y + tiles.height - 6)
  await page.mouse.down()
  await page.mouse.move(closed.x + 60, closed.y + 60, { steps: 12 })
  await page.mouse.up()
  await expect
    .poll(async () => {
      const row = await (
        await request.get(`/api/v1/database-rows/${ids['Order the tiles']}`)
      ).json()
      return [row.values[stage.id], row.values[team.id]]
    })
    .toEqual([option(stage, 'Closed'), option(team, 'North')])
  expect(problems).toEqual([])
})
