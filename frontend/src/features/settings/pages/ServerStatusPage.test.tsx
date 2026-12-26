import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServerStatusPage from './ServerStatusPage'
import { useFailedJobsCount, useServerIssuesCount } from './status/failed'
import { showPage } from './testPage'

const status = {
  worker: { running: true, workers: [{ id: 1, last_heartbeat: new Date().toISOString() }] },
  queue: [
    { task_name: 'imports.run', queue: 'a', waiting: 2, running: 1, failed: 0 },
    { task_name: 'connections.sync', queue: 'a', waiting: 3, running: 0, failed: 0 },
  ],
  failed_jobs: [
    {
      id: 7,
      task_name: 'imports.run',
      error: 'Too large',
      attempts: 3,
      failed_at: new Date().toISOString(),
      queue: 'a',
    },
  ],
  migrations: { current: ['a1'], expected: ['b2'], up_to_date: false },
  storage: {
    attachments: 1,
    bytes: 10,
    trashed_bytes: 0,
    disk_free_bytes: 5,
    disk_total_bytes: 100,
    workspaces: [],
  },
  sections: { search_index: { error: 'no' }, connections: { overdue: 2 } },
}
const usage = {
  since: '2026-12-01',
  workspaces: [
    {
      workspace_id: 'w1',
      workspace_name: 'Acme',
      calls: 2,
      input_tokens: 1,
      output_tokens: 1,
      cost_usd: 1.5,
      unpriced_calls: 0,
    },
    {
      workspace_id: 'gone',
      workspace_name: null,
      calls: 1,
      input_tokens: 1,
      output_tokens: 1,
      cost_usd: 0.5,
      unpriced_calls: 0,
    },
  ],
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('opens on the failed jobs, retries one and says on each line what is wrong', async () => {
  const { sent } = showPage(ServerStatusPage, {
    'GET instance/status': status,
    'GET instance/usage': usage,
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Try again: Imports' }))
  await waitFor(() => expect(sent[0]?.path).toBe('instance/status/jobs/7/retry'))
  expect(screen.getByText('To be updated')).toBeInTheDocument()
  expect(screen.getByText(/^Almost full/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Search index\s*Not answering/ })).toBeInTheDocument()
  expect(await screen.findByText('About $2.00 in the last 30 days')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: /^Waiting/ }))
  // The two kinds of import are one row.
  expect(screen.getByRole('row', { name: /^Imports.* 5 1 0$/ })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: /^Database/ }))
  expect(screen.getByText('make migrate')).toBeInTheDocument()
})

it('says why a failed job went away when its work waits already', async () => {
  let reads = 0
  showPage(ServerStatusPage, {
    'GET instance/status': () => {
      reads += 1
      return status
    },
    'GET instance/usage': usage,
    'POST instance/status/jobs/7/retry': () =>
      new Response(JSON.stringify({ detail: 'Queued', code: 'job.already_queued', params: {} }), {
        status: 409,
        headers: { 'content-type': 'application/json' },
      }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Try again: Imports' }))
  expect(
    await screen.findAllByText(
      'This work is already waiting in the queue, so the failed entry was removed.',
    ),
  ).not.toHaveLength(0)
  // The list is read again.
  await waitFor(() => expect(reads).toBe(2))
})

it('says once that the check did not answer, and still shows the costs', async () => {
  showPage(ServerStatusPage, {
    'GET instance/status': () =>
      new Response(JSON.stringify({ detail: 'Down', code: 'server.error', params: {} }), {
        status: 500,
        headers: { 'content-type': 'application/json' },
      }),
    'GET instance/usage': usage,
  })
  expect(await screen.findByText('About $2.00 in the last 30 days')).toBeInTheDocument()
  expect(await screen.findAllByRole('alert')).toHaveLength(1)
})

it('counts for the index only when asked to', async () => {
  function Counts({ enabled }: { enabled: boolean }) {
    return <p>{`${useFailedJobsCount(enabled)} of ${useServerIssuesCount(enabled)}`}</p>
  }
  showPage(() => <Counts enabled />, { 'GET instance/status': status })
  expect(await screen.findByText('1 of 4')).toBeInTheDocument()
  showPage(() => <Counts enabled={false} />, { 'GET instance/status': status })
  expect(await screen.findByText('0 of 0')).toBeInTheDocument()
  expect(fetch).not.toHaveBeenCalled()
})
