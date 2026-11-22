import { expect, test } from '@playwright/test'
import { addMember, createWorkspace, signedIn, signInAdmin } from './support'

test('an editor sets and removes a board icon from the header and menu', async ({
  page,
  browser,
}) => {
  test.setTimeout(60_000)
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Board Icons', 'board-icons')
  const madeProject = await page.request.post(`/api/v1/workspaces/${workspace.id}/projects`, {
    data: { name: 'Orbits', visibility: 'workspace', default_level_rank: 0 },
  })
  expect(madeProject.ok()).toBe(true)
  const project = (await madeProject.json()) as { id: string; slug: string }
  const projectUrl = `/w/${workspace.slug}/p/${project.slug}`
  const madePage = await page.request.post(`/api/v1/projects/${project.id}/pages`, {
    data: { title: 'Flight notes', level_rank: 0 },
  })
  expect(madePage.ok()).toBe(true)
  const parent = (await madePage.json()) as { id: string }
  const madeBoard = await page.request.post(`/api/v1/projects/${project.id}/whiteboards`, {
    data: { title: 'Trajectory sketch', parent_page_id: parent.id },
  })
  expect(madeBoard.ok()).toBe(true)
  const board = (await madeBoard.json()) as { id: string }
  const boardUrl = `${projectUrl}/whiteboards/${board.id}`

  await page.goto(boardUrl)
  await expect(page.locator('.excalidraw .interactive')).toBeVisible()
  const addIcon = page.getByRole('button', { name: 'Add icon' })
  const picker = page.getByRole('dialog', { name: 'Icon' })
  await addIcon.focus()
  await page.keyboard.press('Enter')
  const searchEmoji = picker.getByRole('searchbox', { name: 'Search emoji' })
  await expect(searchEmoji).toBeFocused()
  await searchEmoji.fill('rocket')
  await picker.getByRole('option', { name: 'rocket', exact: true }).click()
  const changeIcon = page.getByRole('button', { name: 'Change icon' })
  await expect(changeIcon).toHaveText('🚀')

  await page.reload()
  await expect(changeIcon).toHaveText('🚀')
  await page.getByRole('button', { name: 'Add to favourites' }).click()
  await page.getByRole('button', { name: 'Only Board Icons', exact: true }).click()
  const sidebar = page.getByRole('complementary', { name: 'Workspace' })
  const favourite = sidebar.getByRole('navigation', { name: 'Favourites' }).getByRole('link', {
    name: /Trajectory sketch/,
  })
  await expect(favourite).toContainText('🚀')
  await expect(sidebar.getByRole('link', { name: 'Flight notes', exact: true })).toBeVisible()
  const expand = sidebar.getByRole('button', { name: 'Expand Flight notes' })
  if (await expand.count()) await expand.click()
  const treeRow = sidebar
    .getByRole('link', { name: 'Trajectory sketch', exact: true })
    .locator('..')
  await expect(treeRow).toContainText('🚀')

  await page.getByRole('button', { name: /^Search or jump to/ }).click()
  const palette = page.getByRole('dialog', { name: 'Search or jump to' })
  await palette.getByRole('combobox').fill('trajectory')
  const suggestion = palette.getByRole('group', { name: 'Pages' }).getByRole('option', {
    name: /Trajectory sketch/,
  })
  await expect(suggestion).toContainText('🚀')
  await page.keyboard.press('Escape')

  const viewer = {
    name: 'Board Reader',
    email: 'icon-reader@example.com',
    password: 'observing-trajectory',
  }
  await addMember(page.request, browser, workspace.id, viewer, 'viewer')
  const reader = await signedIn(browser, viewer)
  try {
    const readerPage = await reader.newPage()
    await readerPage.goto(boardUrl)
    await expect(readerPage.getByRole('navigation', { name: 'Breadcrumb' })).toContainText(
      '🚀 Trajectory sketch',
    )
    await expect(readerPage.getByRole('button', { name: 'Change icon' })).toHaveCount(0)
    await readerPage.getByRole('button', { name: 'Whiteboard actions' }).click()
    await expect(readerPage.getByRole('menuitem', { name: 'Change icon' })).toHaveCount(0)
  } finally {
    await reader.close()
  }

  await page.getByRole('button', { name: 'Whiteboard actions' }).click()
  await page.getByRole('menuitem', { name: 'Change icon' }).click()
  await expect(picker).toBeVisible()
  await picker.getByRole('button', { name: 'Remove' }).click()
  await expect(addIcon).toBeVisible()
  await expect(favourite).not.toContainText('🚀')
  await expect(treeRow).not.toContainText('🚀')

  await page.reload()
  await expect(addIcon).toBeVisible()
})
