import { expect, test } from '@playwright/test'
import { startFakeModel } from './fakeModel'
import type { FakeModel } from './fakeModel'

let model: FakeModel

test.beforeEach(async () => {
  model = await startFakeModel()
})

test.afterEach(async () => {
  await model.close()
})

test('preview, collaborate and undo a writing edit, then ask from the page card', async ({
  page,
  request,
  browser,
}) => {
  const person = { email: 'writing@example.com', password: 'a-long-writing-password' }
  const setup = await request.post('/api/v1/auth/setup', {
    data: { setup_token: 'e2e-setup-token', name: 'Page Writer', ...person },
  })
  expect(setup.ok()).toBe(true)
  const workspace = await (
    await request.post('/api/v1/workspaces', { data: { name: 'Writing' } })
  ).json()
  const project = await (
    await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name: 'Playbook', visibility: 'workspace', default_level_rank: 10 },
    })
  ).json()
  const doc = await (
    await request.post(`/api/v1/projects/${project.id}/pages`, {
      data: { title: 'Launch plan' },
    })
  ).json()
  const base = `/api/v1/pages/${doc.id}`
  expect(
    (
      await request.put(`${base}/content`, {
        data: { base_version: 0, text: 'Keep the old text and the ending.' },
      })
    ).ok(),
  ).toBe(true)
  const context = await browser.newContext({ storageState: await request.storageState() })
  await page.context().addCookies((await request.storageState()).cookies)
  const peer = await context.newPage()
  const url = `/w/${workspace.slug}/p/${project.slug}/pages/${doc.id}`

  for (const level_rank of [10, 20]) {
    const response = await request.post('/api/v1/memory/items', {
      data: {
        kind: 'note',
        project_id: project.id,
        title: level_rank === 10 ? 'Launch note' : 'Restricted launch note',
        body: 'What is the plan? Launch in March.',
        level_rank,
      },
    })
    expect(response.ok()).toBe(true)
  }
  await expect
    .poll(async () => {
      const response = await request.get(`/api/v1/workspaces/${workspace.id}/search?q=launch`)
      const { hits } = await response.json()
      return hits.filter((item: { item_type: string }) => item.item_type === 'note').length
    })
    .toBe(2)

  const settings = `/api/v1/workspaces/${workspace.id}/settings`
  const editor = page.locator('.bn-editor')
  await page.goto(url)
  await expect(editor).toContainText('Keep the old text and the ending.')
  await editor.press('End')
  await page.keyboard.type('/')
  await expect(page.getByRole('note')).toContainText('needs a model')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Backspace')

  expect(
    (
      await request.put(`/api/v1/workspaces/${workspace.id}/models/fast`, {
        data: {
          provider: 'openai_compatible',
          model: 'fake-fast',
          base_url: model.url,
          api_key: 'sk-fake',
        },
      })
    ).ok(),
  ).toBe(true)
  expect((await request.patch(settings, { data: { external_processing_max_rank: 0 } })).ok()).toBe(
    true,
  )
  const availability = () =>
    page.waitForResponse(
      (response) =>
        response.url().endsWith(`${base}/writing`) && response.request().method() === 'GET',
    )
  const blockedStatus = availability()
  await page.reload()
  await blockedStatus
  await expect(editor).toContainText('Keep the old text and the ending.')
  await editor.click()
  await page.keyboard.press('ControlOrMeta+j')
  await expect(page.getByText('Nothing was sent.', { exact: false })).toBeVisible()

  expect(
    (await request.patch(settings, { data: { external_processing_max_rank: null } })).ok(),
  ).toBe(true)
  model.rewrite = 'new text'
  const ready = availability()
  await page.reload()
  await ready
  await peer.goto(url)
  const peerEditor = peer.locator('.bn-editor')
  const peerText = () =>
    peerEditor.evaluate((element) => {
      const content = element.cloneNode(true) as Element
      content
        .querySelectorAll('.bn-collaboration-cursor__base')
        .forEach((cursor) => cursor.remove())
      return content.textContent
    })
  await expect(peerEditor).toContainText('Keep the old text and the ending.')
  await editor.click()
  await editor.evaluate((element) => {
    const text = element.querySelector('.bn-inline-content')!.firstChild!
    const range = document.createRange()
    range.setStart(text, 9)
    range.setEnd(text, 17)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
  })
  await page.getByRole('button', { name: 'Assistant', exact: true }).click()
  await page.getByRole('button', { name: 'Translate', exact: true }).click()
  const rewrite = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && response.url().endsWith(`${base}/writing`),
  )
  await page.getByRole('button', { name: 'Into English' }).click()
  expect((await rewrite).ok()).toBe(true)
  await expect(page.getByRole('region', { name: 'Preview' })).toContainText('new text')
  await expect(editor).toHaveText('Keep the old text and the ending.')
  await page.getByRole('button', { name: 'Replace', exact: true }).click()
  await expect(editor).toHaveText('Keep the new text and the ending.')
  await expect.poll(peerText).toBe('Keep the new text and the ending.')
  await expect
    .poll(async () => {
      const response = await request.get(`${base}/revisions`)
      const revisions = await response.json()
      return revisions.some((revision: { agent: string }) => revision.agent === 'assistant')
    })
    .toBe(true)
  await page.keyboard.press('ControlOrMeta+z')
  await expect(editor).toHaveText('Keep the old text and the ending.')
  await expect.poll(peerText).toBe('Keep the old text and the ending.')

  model.rewrite = 'Launch in March [1, 2].'
  await editor.evaluate((element) => {
    element.focus()
    const line = element.querySelector('.bn-inline-content')!
    window.getSelection()!.collapse(line, line.childNodes.length)
  })
  await page.keyboard.press('Enter')
  await page.keyboard.press('ControlOrMeta+j')
  await page.getByRole('button', { name: 'Ask about this page', exact: true }).click()
  const card = page.getByRole('region', { name: 'Ask about this page' })
  await card.getByRole('button', { name: 'Page and memory' }).click()
  await card.getByRole('textbox').fill('What is the plan?')
  await card.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(card.getByText('Some material was left out.', { exact: false })).toBeVisible()
  await expect(card.getByRole('link', { name: 'Launch note' })).toBeVisible()
  await expect(card.getByRole('link', { name: 'Ask across all memory' })).toBeVisible()
  await card.getByRole('button', { name: 'Insert with citation' }).click()
  await expect(editor).toContainText('Launch in March')
  await expect
    .poll(async () => {
      const response = await request.get(`${base}/content`)
      const { content } = await response.json()
      return JSON.stringify(content).match(/"type":"memoryCitation"/g)?.length ?? 0
    })
    .toBe(1)
  await expect(peerEditor).toContainText('Launch in March')
  await card.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(peerEditor).not.toContainText('Launch in March')
  const followUp = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && response.url().endsWith(`${base}/question`),
  )
  await card.getByRole('textbox').fill('When?')
  await card.getByRole('button', { name: 'Ask', exact: true }).click()
  expect((await followUp).ok()).toBe(true)
  await card.getByRole('button', { name: /close/i }).click()
  await editor.click()
  await editor.press('End')
  await page.keyboard.type('@Page Writer')
  await page.getByRole('option', { name: 'Page Writer', exact: true }).click()
  await expect(peerEditor).toContainText('@Page Writer')
  await context.close()
})
