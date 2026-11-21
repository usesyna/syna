import { execFileSync, spawn } from 'node:child_process'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

test('Claude Code setup updates the command and offers the bundle and skill', async ({ page }) => {
  await signInAdmin(page.request)
  const workspace = await createWorkspace(page.request, 'Code Lab', 'code-lab')
  const projects = await page.request.get(`/api/v1/workspaces/${workspace.id}/projects`)
  expect(projects.ok()).toBe(true)
  const [project] = await projects.json()
  const previous = await page.request.post('/api/v1/mcp/claude-code/install', {
    data: {
      project_id: project.id,
      scope: 'repository',
      level_rank: 0,
      hooks: ['save'],
      issue_link: true,
    },
  })
  expect(previous.ok()).toBe(true)
  const { binding_id, url } = await previous.json()
  const oldToken = await page.request.get(`${new URL(url).pathname}?file=token`)
  expect(oldToken.ok()).toBe(true)
  const [previousToken] = await (await page.request.get('/api/v1/auth/tokens')).json()
  await page.goto('/settings/you/tokens')
  await page.getByRole('link', { name: 'Connect Claude Code' }).click()
  await expect(page.getByRole('heading', { name: 'Connect Claude Code', level: 1 })).toBeVisible()
  await page.getByLabel('Workspace', { exact: true }).selectOption({ label: 'Code Lab' })
  await page.getByRole('checkbox', { name: /Save at the end/ }).uncheck()
  await page.getByRole('checkbox', { name: /Session diary/ }).uncheck()
  await expect(page.getByText(/Claude Code token · Read only/)).toBeVisible()
  await expect(page.getByLabel('Terminal, in the repository')).toHaveText(/curl .*\/bootstrap.*sh/)
  await page.getByText('Show what it adds to .claude/settings.local.json').click()
  await expect(page.locator('details[open] pre')).toContainText('SessionStart')
  await expect(page.locator('details[open] pre')).not.toContainText('SessionEnd')
  await page.getByRole('button', { name: 'Download the files' }).click()
  await expect(page.getByRole('button', { name: 'Download token' })).toBeEnabled()

  const bundle = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download all as ZIP' }).click()
  expect((await bundle).suggestedFilename()).toBe('syna-claude-code.zip')
  await page.getByLabel('Previous installation ID').fill(binding_id)
  await page.getByRole('button', { name: 'Revoke previous token' }).click()
  await expect(page.getByRole('status')).toContainText('Previous token revoked')
  const tokens = await (await page.request.get('/api/v1/auth/tokens')).json()
  expect(tokens).toHaveLength(1)
  expect(tokens[0].id).not.toBe(previousToken.id)
  expect(tokens[0].read_only).toBe(true)
  const skill = page.waitForEvent('download')
  await page.getByRole('link', { name: 'Download the skill' }).click()
  expect((await skill).suggestedFilename()).toBe('syna-skill.zip')

  await page.getByRole('link', { name: 'Tokens and agents', exact: true }).last().click()
  await page.getByRole('button', { name: 'Claude Code', exact: true }).click()
  await expect(page.getByText('Context at start', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Change hooks' }).click()
  await expect(page.getByRole('checkbox', { name: /Context at start/ })).toBeChecked()
  await expect(page.getByRole('checkbox', { name: /Save at the end/ })).not.toBeChecked()
})

test('the terminal waits for explicit browser approval before installing', async ({ page }) => {
  await signInAdmin(page.request)
  await createWorkspace(page.request, 'Terminal Lab', 'terminal-lab')
  const before = await (await page.request.get('/api/v1/auth/tokens')).json()
  await page.goto('/settings/you/tokens/connect?client=claude-code&workspace=terminal-lab')
  const snippet = page.getByLabel('Terminal, in the repository')
  await expect(snippet).toContainText('/bootstrap')
  const command = await snippet.innerText()
  const home = await mkdtemp(join(tmpdir(), 'syna-claude-home-'))
  const repository = await mkdtemp(join(tmpdir(), 'syna-claude-repo-'))
  execFileSync('git', ['init', '-q', repository])
  const terminal = spawn('sh', ['-c', command], {
    cwd: repository,
    env: { ...process.env, HOME: home, LC_ALL: 'C' },
  })
  const exit = new Promise<number | null>((resolve, reject) => {
    terminal.once('error', reject)
    terminal.once('close', resolve)
  })
  let output = ''
  terminal.stdout.on('data', (chunk: Buffer) => {
    output += chunk.toString()
  })
  try {
    await expect.poll(() => output).toMatch(/#approve=\S+\nApproval code: [A-F0-9]{12}/)
    const [, url, code] =
      /^(https?:\/\/\S+#approve=\S+)\nApproval code: ([A-F0-9]{12})$/m.exec(output) ?? []
    if (!url || !code) throw new Error('The installer did not print an approval link and code')
    await page.goto(url)
    await expect(
      page.getByRole('heading', { name: 'Approve Claude Code installation' }),
    ).toBeVisible()
    await expect(page.getByText(code, { exact: true })).toBeVisible()
    const tokens = await page.request.get('/api/v1/auth/tokens')
    expect(await tokens.json()).toEqual(before)
    await page.getByRole('button', { name: 'Approve installation' }).click()
    await expect(page.getByRole('status')).toContainText('Installation approved')
    expect(await exit).toBe(0)
    const config = await readFile(join(repository, '.mcp.json'), 'utf8')
    expect(JSON.parse(config).mcpServers).toEqual({})
    expect(config).not.toContain('syna_pat_')
  } finally {
    terminal.kill()
    await Promise.all([
      rm(home, { recursive: true, force: true }),
      rm(repository, { recursive: true, force: true }),
    ])
  }
})
