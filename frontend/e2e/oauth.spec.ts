import { createHash, randomBytes } from 'node:crypto'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, BrowserContext, Page } from '@playwright/test'
import {
  OIDC_URL,
  ada,
  createWorkspace,
  fillSignIn,
  openLine,
  signInAdmin,
  watchConsole,
} from './support'

// An MCP client (ChatGPT, Claude.ai) connecting with OAuth: it registers, sends the person to
// Syna, who signs in and chooses what to allow, then it exchanges the code for its tokens.
test.describe.configure({ mode: 'serial' })

// Where the client waits for the person to come back: answered here, never reached.
const CALLBACK = 'http://127.0.0.1:5999/callback'

let context: BrowserContext
let page: Page
let problems: string[]
let clientId: string
/** The address of the web application under test: every URL Syna gives out starts with it. */
const origin = () => new URL(test.info().project.use.baseURL ?? '').origin

function pkce() {
  const verifier = randomBytes(32).toString('base64url')
  return { verifier, challenge: createHash('sha256').update(verifier).digest('base64url') }
}

function authorizeUrl(challenge: string, state: string): string {
  const params = new URLSearchParams({
    response_type: 'code',
    client_id: clientId,
    redirect_uri: CALLBACK,
    code_challenge: challenge,
    code_challenge_method: 'S256',
    state,
    resource: `${origin()}/mcp`,
  })
  return `/api/v1/oauth/authorize?${params}`
}

/** Where the browser was sent back to, once the person answered. */
async function returned(): Promise<URLSearchParams> {
  await page.waitForURL((url) => url.href.startsWith(CALLBACK))
  return new URL(page.url()).searchParams
}

async function mcpInitialize(request: APIRequestContext, token: string) {
  return request.post('/mcp', {
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json, text/event-stream' },
    data: {
      jsonrpc: '2.0',
      id: 1,
      method: 'initialize',
      params: {
        protocolVersion: '2025-06-18',
        capabilities: {},
        clientInfo: { name: 'e2e', version: '1' },
      },
    },
  })
}

test.beforeAll(async ({ browser, playwright }) => {
  const admin = await playwright.request.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  await signInAdmin(admin)
  await createWorkspace(admin, 'Connected Lab', 'connected-lab')
  await admin.dispose()

  context = await browser.newContext()
  await context.route(`${CALLBACK}**`, (route) =>
    route.fulfill({ contentType: 'text/plain', body: 'Back at the client' }),
  )
  page = await context.newPage()
  problems = watchConsole(page)
})

test.afterAll(async () => {
  expect(problems).toEqual([])
  await context?.close()
})

test('the metadata tells a client where to register and ask', async () => {
  const challenge = await context.request.post('/mcp', { data: {} })
  expect(challenge.status()).toBe(401)
  expect(challenge.headers()['www-authenticate']).toContain(
    `resource_metadata="${origin()}/.well-known/oauth-protected-resource/mcp"`,
  )
  const resource = await context.request.get('/.well-known/oauth-protected-resource/mcp')
  expect(await resource.json()).toMatchObject({ authorization_servers: [origin()] })
  const server = await (await context.request.get('/.well-known/oauth-authorization-server')).json()
  expect(server.registration_endpoint).toBe(`${origin()}/api/v1/oauth/register`)

  const registered = await context.request.post('/api/v1/oauth/register', {
    data: {
      client_name: 'Lab Assistant',
      redirect_uris: [CALLBACK],
      token_endpoint_auth_method: 'none',
    },
  })
  expect(registered.status()).toBe(201)
  clientId = (await registered.json()).client_id
})

test('the person signs in, chooses what to allow, and the client gets its tokens', async () => {
  const { verifier, challenge } = pkce()
  await page.goto(authorizeUrl(challenge, 'first'))

  // Not signed in yet: sign-in comes first, then the consent page.
  await expect(page).toHaveURL(/\/login\?next=/)
  await fillSignIn(page, ada)
  await expect(page.getByRole('heading', { name: 'Connect Lab Assistant to Syna' })).toBeVisible()
  await expect(page.getByText('http://127.0.0.1:5999', { exact: true })).toBeVisible()
  await expect(page.getByText('A local app receives this access', { exact: false })).toBeVisible()
  await expect(
    page.getByText('Create, change or delete anything in your workspaces.'),
  ).toBeVisible()

  await page.getByLabel('Workspace', { exact: true }).selectOption({ label: 'Connected Lab' })
  await page.getByRole('radio', { name: 'Read and write' }).click()
  await expect(page.getByText('Create, change or delete anything in your workspaces.')).toBeHidden()
  await page.getByRole('button', { name: 'Allow' }).click()

  const params = await returned()
  expect(params.get('state')).toBe('first')
  expect(params.get('iss')).toBe(origin())
  const tokens = await context.request.post('/api/v1/oauth/token', {
    form: {
      grant_type: 'authorization_code',
      client_id: clientId,
      code: params.get('code') ?? '',
      code_verifier: verifier,
      redirect_uri: CALLBACK,
    },
  })
  expect(tokens.status()).toBe(200)
  const { access_token: access, refresh_token: refresh } = await tokens.json()
  expect((await mcpInitialize(context.request, access)).status()).toBe(200)

  const renewed = await context.request.post('/api/v1/oauth/token', {
    form: { grant_type: 'refresh_token', client_id: clientId, refresh_token: refresh },
  })
  expect(renewed.status()).toBe(200)
  expect((await mcpInitialize(context.request, access)).status()).toBe(401)
  expect((await mcpInitialize(context.request, (await renewed.json()).access_token)).status()).toBe(
    200,
  )
})

test('the connection is listed with the apps and can be disconnected', async () => {
  await page.goto('/settings/you/tokens')
  const name = 'Lab Assistant (http://127.0.0.1:5999)'
  const listed = page.locator('[data-line^="app:"]').filter({ hasText: name })
  await expect(listed).toContainText('Reads and writes in Connected Lab')
  const app = await openLine(page, (await listed.getAttribute('data-line'))!)
  // It came back to an address of this computer, and it holds no key to show.
  await expect(app.getByText('On your computer', { exact: true })).toBeVisible()
  await expect(app.getByText(/^It stops on /)).toBeVisible()
  await expect(app.getByText(/syna_pat_/)).toHaveCount(0)
  await app.getByRole('button', { name: 'Disconnect' }).click()
  await page
    .getByRole('dialog', { name: `Disconnect ${name}?` })
    .getByRole('button', { name: 'Disconnect' })
    .click()
  await expect(page.getByText(`${name} is disconnected.`, { exact: true })).toBeVisible()
  await expect(listed).toHaveCount(0)
})

test('denying sends the client back with a refusal', async () => {
  const { challenge } = pkce()
  await page.goto(authorizeUrl(challenge, 'second'))
  await page.getByRole('button', { name: 'Deny' }).click()
  const params = await returned()
  expect(params.get('error')).toBe('access_denied')
  expect(params.get('state')).toBe('second')
})

test('a refused request is told on a page of Syna, never at the callback', async () => {
  const { challenge } = pkce()
  const wrong = authorizeUrl(challenge, 'third').replace(
    encodeURIComponent(`${origin()}/mcp`),
    encodeURIComponent('https://other.example/mcp'),
  )
  await page.goto(wrong)
  await expect(page).toHaveURL(`${origin()}/oauth/error?error=invalid_target`)
  await expect(page.getByRole('heading', { name: "This app can't connect" })).toBeVisible()
  await expect(
    page.getByText('The app asked for access to something other than the MCP server of this Syna.'),
  ).toBeVisible()
})

test('sign-in and consent never show inside another site', async ({ browser, baseURL }) => {
  const elsewhere = await browser.newContext()
  const framing = await elsewhere.newPage()
  // Another site: the identity provider of the suite, a real local server.
  await framing.goto(`${OIDC_URL}/.well-known/openid-configuration`)
  /** Where a frame of this address, put in a page of another site, ends up. */
  async function framed(path: string): Promise<string> {
    await framing.evaluate(async (src) => {
      document.querySelector('iframe')?.remove()
      const frame = document.createElement('iframe')
      const loaded = new Promise((resolve) => (frame.onload = resolve))
      frame.src = src
      document.body.append(frame)
      await loaded
    }, `${baseURL}${path}`)
    return (
      framing
        .frames()
        .find((frame) => frame !== framing.mainFrame())
        ?.url() ?? ''
    )
  }

  // What allows framing loads in the frame; the pages of the app never do.
  expect(await framed('/api/v1/health')).toBe(`${baseURL}/api/v1/health`)
  expect(await framed('/login')).not.toContain('/login')
  expect(await framed('/oauth/consent?request=00000000-0000-0000-0000-000000000000')).not.toContain(
    '/oauth/',
  )
  const page = await elsewhere.request.get('/login')
  expect(page.headers()['content-security-policy']).toBe("frame-ancestors 'none'")
  await elsewhere.close()
})
