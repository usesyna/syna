import { execFileSync, spawn } from 'node:child_process'
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { createWorkspace, openLine, settingLine, signInAdmin } from './support'

test('Claude Code setup updates the command and offers the bundle and skill', async ({ page }) => {
  await signInAdmin(page.request)
  await createWorkspace(page.request, 'Code Lab', 'code-lab')
  const before = await (await page.request.get('/api/v1/auth/tokens')).json()
  await page.goto('/settings/you/tokens')
  await settingLine(page, 'you.connect').getByRole('button', { name: 'Connect' }).click()
  const dialog = page.getByRole('dialog', { name: 'Connect an assistant' })
  await dialog.getByRole('radio', { name: /^Claude Code/ }).click()
  await dialog
    .getByRole('combobox', { name: 'Workspace', exact: true })
    .selectOption({ label: 'Code Lab' })
  await expect(dialog.getByText('Reads and writes only in General', { exact: false })).toBeVisible()
  await dialog.getByRole('button', { name: /^Advanced/ }).click()
  await dialog.getByRole('checkbox', { name: 'Saves what it learned at the end' }).uncheck()
  await dialog.getByRole('checkbox', { name: 'Keeps a diary of every session' }).uncheck()
  await expect(dialog.getByText('Reads only in General', { exact: false })).toBeVisible()
  await expect(page.getByLabel('Terminal, in the repository')).toHaveText(/curl .*\/bootstrap.*sh/)
  await page.getByText('Show what it adds to .claude/settings.local.json').click()
  await expect(page.locator('details[open] pre')).toContainText('SessionStart')
  await expect(page.locator('details[open] pre')).not.toContainText('SessionEnd')
  await page.getByRole('button', { name: 'Download the same files' }).click()
  await expect(page.getByRole('button', { name: 'Download token' })).toBeEnabled()

  const bundle = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download all as ZIP' }).click()
  const downloaded = await bundle
  expect(downloaded.suggestedFilename()).toBe('syna-claude-code.zip')
  expect(await (await page.request.get('/api/v1/auth/tokens')).json()).toEqual(before)
  const installation = await mkdtemp(join(tmpdir(), 'syna-claude-bundle-'))
  const repository = join(installation, 'repo')
  const home = join(installation, 'home')
  try {
    await mkdir(repository)
    await mkdir(home)
    execFileSync('git', ['init', '-q', repository])
    execFileSync('unzip', ['-q', (await downloaded.path())!, '-d', installation])
    execFileSync('python3', ['-I', '-S', join(installation, 'syna-claude.py'), 'install'], {
      cwd: repository,
      env: { ...process.env, HOME: home, LC_ALL: 'C' },
    })
    const settings = JSON.parse(
      await readFile(join(repository, '.claude/settings.local.json'), 'utf8'),
    )
    expect(Object.keys(settings.hooks)).toEqual(['SessionStart'])
  } finally {
    await rm(installation, { recursive: true, force: true })
  }
  const tokens = await (await page.request.get('/api/v1/auth/tokens')).json()
  expect(tokens).toHaveLength(before.length + 1)
  expect(tokens[0].read_only).toBe(true)
  const skill = page.waitForEvent('download')
  await page.goto('/settings/you/tokens?open=you.skill')
  await settingLine(page, 'you.skill').getByRole('link', { name: 'Download' }).click()
  expect((await skill).suggestedFilename()).toBe('syna-skill.zip')

  const app = await openLine(page, `app:${tokens[0].id}`)
  await expect(app).toContainText('Claude Code')
  await expect(app.getByText('Tells it about the project at the start')).toBeVisible()
  await expect(app.getByText('Saves what it learned at the end')).toHaveCount(0)
  await app.getByRole('button', { name: 'Change what it does by itself' }).click()
  const change = page.getByRole('dialog', { name: 'Change what it does by itself' })
  await change.getByRole('button', { name: /^Advanced/ }).click()
  await expect(
    change.getByRole('checkbox', { name: 'Tells it about the project at the start' }),
  ).toBeChecked()
  await expect(
    change.getByRole('checkbox', { name: 'Saves what it learned at the end' }),
  ).not.toBeChecked()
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
    const approval = page.getByRole('dialog', { name: 'Connect Claude Code?' })
    await expect(approval).toBeVisible()
    await expect(approval.getByText(code, { exact: true })).toBeVisible()
    const tokens = await page.request.get('/api/v1/auth/tokens')
    expect(await tokens.json()).toEqual(before)
    await approval.getByRole('button', { name: 'Allow' }).click()
    await expect(
      approval.getByRole('status').filter({ hasText: 'Go back to the terminal to finish' }),
    ).toBeVisible()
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
