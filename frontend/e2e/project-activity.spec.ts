import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signInAdmin, signedIn } from './support'

const reader = {
  name: 'Rita Activity',
  email: 'rita.activity@example.com',
  password: 'reading-the-handbook',
}

test('the project overview opens just the updates and verified facts each reader can see', async ({
  page,
  browser,
}) => {
  test.slow() // This scenario waits for several debounced realtime refreshes.
  const request = page.context().request
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Activity Studio', 'activity-studio')
  async function createProject(name: string) {
    const response = await request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
      data: { name, default_level_rank: 10 },
    })
    expect(response.ok()).toBe(true)
    return (await response.json()) as { id: string; slug: string }
  }
  const handbook = await createProject('Handbook')
  const quiet = await createProject('Quiet')
  await addMember(request, browser, workspace.id, reader, 'viewer')

  async function createPage(title: string, fields: { level_rank?: number; private?: boolean }) {
    const response = await request.post(`/api/v1/projects/${handbook.id}/pages`, {
      data: { title, ...fields },
    })
    expect(response.ok()).toBe(true)
    return (await response.json()) as { id: string }
  }
  const policy = await createPage('Expense policy', { level_rank: 10 })
  await createPage('Confidential budget', { level_rank: 30 })
  await createPage('Private draft', { private: true })
  for (const [version, content] of ['Keep receipts.', 'Keep all receipts.'].entries()) {
    const response = await request.put(`/api/v1/pages/${policy.id}/content`, {
      data: { base_version: version, text: content },
    })
    expect(response.ok()).toBe(true)
  }

  async function verifyFact(title: string, level: number) {
    const response = await request.post('/api/v1/memory/items', {
      data: {
        kind: 'fact',
        project_id: handbook.id,
        level_rank: level,
        title,
        body: title,
      },
    })
    expect(response.ok()).toBe(true)
    const item = (await response.json()) as { id: string }
    const verified = await request.put(`/api/v1/memory/items/${item.id}/verified`, {
      data: { verified: true },
    })
    expect(verified.ok()).toBe(true)
    return item
  }
  const publicFact = await verifyFact('Receipts are required', 10)
  await verifyFact('Acquisition approved', 30)

  const base = `/w/${workspace.slug}/p/${handbook.slug}`
  await page.goto(base)
  await expect(page.getByText('Last 7 days')).toBeVisible()
  await page.getByRole('button', { name: '3 pages updated' }).click()
  const ownerPages = page.getByRole('dialog', { name: 'Updated pages' })
  await expect(ownerPages.getByRole('link')).toHaveCount(3)
  await expect(ownerPages.getByRole('link', { name: /Private draft/ })).toBeVisible()
  await expect(ownerPages.getByRole('link', { name: /Confidential budget/ })).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '2 facts verified' }).click()
  await expect(
    page.getByRole('dialog', { name: 'Verified facts' }).getByRole('link', { name: /Acquisition/ }),
  ).toBeVisible()

  const readerContext = await signedIn(browser, reader)
  try {
    const readerPage = await readerContext.newPage()
    const connected = readerPage.waitForEvent('websocket', (socket) =>
      new URL(socket.url()).pathname.endsWith('/api/v1/realtime'),
    )
    await readerPage.goto(base)
    await connected
    await readerPage.getByRole('button', { name: '1 page updated' }).click()
    const updated = readerPage.getByRole('dialog', { name: 'Updated pages' })
    await expect(updated.getByRole('link')).toHaveCount(1)
    await createPage('Mileage policy', { level_rank: 10 })
    await expect(readerPage.getByRole('button', { name: '2 pages updated' })).toBeVisible()
    await expect(updated.getByRole('link', { name: /Mileage policy/ })).toBeVisible()
    await updated.getByRole('link', { name: /Expense policy/ }).click()
    await expect(readerPage).toHaveURL(`${base}/pages/${policy.id}`)

    await readerPage.goto(base)
    await readerPage.getByRole('button', { name: '1 fact verified' }).click()
    const facts = readerPage.getByRole('dialog', { name: 'Verified facts' })
    await expect(facts.getByRole('link')).toHaveCount(1)
    const addedFact = await verifyFact('Mileage is reimbursable', 10)
    await expect(readerPage.getByRole('button', { name: '2 facts verified' })).toBeVisible()
    const added = facts.getByRole('link', { name: /Mileage is reimbursable/ })
    await expect(added).toBeVisible()
    const unverified = await request.put(`/api/v1/memory/items/${addedFact.id}/verified`, {
      data: { verified: false },
    })
    await expect(unverified).toBeOK()
    await expect(readerPage.getByRole('button', { name: '1 fact verified' })).toBeVisible()
    await expect(added).toHaveCount(0)
    await facts.getByRole('link', { name: /Receipts are required/ }).click()
    await expect(readerPage).toHaveURL(`/w/${workspace.slug}/memories/${publicFact.id}`)
    await expect(readerPage.getByRole('heading', { name: 'Receipts are required' })).toBeVisible()

    await readerPage.goto(base)
    const updatedCount = readerPage.getByRole('button', { name: '2 pages updated' })
    await updatedCount.click()
    await expect(updated.getByRole('link', { name: /Expense policy/ })).toBeVisible()
    const privatePolicy = await request.put(`/api/v1/pages/${policy.id}/privacy`, {
      data: { mode: 'self', confirm: true },
    })
    await expect(privatePolicy).toBeOK()
    await expect(updatedCount).toHaveCount(0)
    await expect(readerPage.getByRole('button', { name: '1 page updated' })).toBeVisible()
    await expect(updated.getByRole('link', { name: /Expense policy/ })).toHaveCount(0)
    await expect(readerPage.getByRole('button', { name: '1 fact verified' })).toBeVisible()

    await readerPage.goto(`/w/${workspace.slug}/p/${quiet.slug}`)
    await expect(readerPage.getByText('No recent changes')).toBeVisible()
  } finally {
    await readerContext.close()
  }
})
