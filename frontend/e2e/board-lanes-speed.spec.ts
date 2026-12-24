import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin, watchConsole } from './support'

const LANES = 8
const STAGES = 5
const ROWS = 260

test('a board with many lanes asks for its cards in a few requests', async ({ page }) => {
  test.setTimeout(120_000)
  const problems = watchConsole(page)
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Many lanes', 'many-lanes')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const database = await (
    await request.post(`/api/v1/projects/${projects[0].id}/databases`, { data: { title: 'Jobs' } })
  ).json()
  const url = `/api/v1/databases/${database.id}`
  const names = (prefix: string, count: number) =>
    Array.from({ length: count }, (_, index) => ({ name: `${prefix} ${index + 1}` }))
  for (const [name, options] of [
    ['Stage', names('Stage', STAGES)],
    ['Team', names('Team', LANES)],
  ] as const) {
    const made = await request.post(`${url}/properties`, {
      data: { name, type: 'select', config: { options } },
    })
    expect(made.ok(), await made.text()).toBe(true)
  }
  const { properties } = await (await request.get(url)).json()
  const [stage, team] = ['Stage', 'Team'].map((name) =>
    properties.find((prop: { name: string }) => prop.name === name),
  )
  for (let start = 0; start < ROWS; start += 20) {
    const made = await Promise.all(
      Array.from({ length: 20 }, (_, index) =>
        request.post(`${url}/rows`, {
          data: {
            title: `Job ${start + index + 1}`,
            values: {
              [stage.id]: stage.config.options[(start + index) % STAGES].id,
              [team.id]: team.config.options[(start + index) % LANES].id,
            },
          },
        }),
      ),
    )
    expect(made.every((response) => response.ok())).toBe(true)
  }
  const view = await request.post(`${url}/views`, {
    data: {
      name: 'By team',
      layout: 'board',
      config: { group_by: stage.id, subgroup_by: team.id },
    },
  })
  expect(view.ok(), await view.text()).toBe(true)
  const { id } = await view.json()

  const asked: string[] = []
  page.on('request', (sent) => {
    if (/\/quer(y|ies)$/.test(sent.url())) asked.push(sent.url())
  })
  const started = Date.now()
  await page.goto(`/w/many-lanes/p/${projects[0].slug}/pages/${database.id}?v=${id}`)
  const first = page.getByRole('region', { name: 'Lane Team 1', exact: true })
  await expect(first.getByRole('button', { name: /Job 1\b/ })).toBeVisible()
  test.info().annotations.push({ type: 'first cards', description: `${Date.now() - started} ms` })
  await page.waitForLoadState('networkidle')
  console.log(`first cards and all: ${Date.now() - started} ms, ${asked.length} requests`)
  // One query a card column would be more than forty.
  expect(asked.length).toBeLessThan(12)

  // The lanes further down fill in as they come near.
  const last = page.getByRole('region', { name: `Lane Team ${LANES}`, exact: true })
  await last.scrollIntoViewIfNeeded()
  await expect(last.getByRole('button', { name: /Job 8\b/ })).toBeVisible()
  expect(problems).toEqual([])
})
