import { expect, test } from '@playwright/test'
import { ada, createWorkspace, signedIn, signInAdmin } from './support'

// What someone started writing on one device is there on another, until it is sent.
test('a draft follows a person to their other device', async ({ browser, request }) => {
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Drafts', 'drafts')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const channel = await (
    await request.post(`/api/v1/projects/${projects[0].id}/channels`, { data: { name: 'plans' } })
  ).json()
  const address = `/w/drafts/c/${channel.id}`
  const laptopContext = await signedIn(browser, ada)
  const phoneContext = await signedIn(browser, ada)
  const [laptop, phone] = [await laptopContext.newPage(), await phoneContext.newPage()]
  const boxOf = (page: typeof laptop) => page.getByRole('textbox', { name: /Message #plans/ })
  const pushed = (page: typeof laptop) =>
    page.waitForResponse(
      (response) => response.url().endsWith('/me/drafts') && response.request().method() === 'PUT',
    )

  await laptop.goto(address)
  await boxOf(laptop).click()
  let heard = pushed(laptop)
  await laptop.keyboard.type('Half a thought')
  expect((await heard).status()).toBe(204)

  await phone.goto(address)
  await expect(boxOf(phone)).toHaveText('Half a thought')
  if (process.env.SHOT) await phone.screenshot({ path: `${process.env.SHOT}-draft.png` })
  await boxOf(phone).click()
  await phone.keyboard.press('End')
  heard = pushed(phone)
  await phone.keyboard.type(', finished')
  await phone.keyboard.press('Enter')
  expect((await heard).status()).toBe(204)
  await expect(phone.getByText('Half a thought, finished')).toBeVisible()

  // Sent from the phone: the laptop does not offer it again.
  await laptop.reload()
  await expect(laptop.getByText('Half a thought, finished')).toBeVisible()
  await expect(boxOf(laptop)).toHaveText('')
  await laptopContext.close()
  await phoneContext.close()
})
