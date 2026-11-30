import { describe, expect, it } from 'vitest'
import { humanize, issuesOf } from './status'
import type { InstanceStatus } from './status'

const healthy: InstanceStatus = {
  worker: { running: true, workers: [{ id: 1, last_heartbeat: '2026-11-17T10:00:00Z' }] },
  queue: [],
  failed_jobs: [],
  migrations: { current: ['abc'], expected: ['abc'], up_to_date: true },
  storage: {
    attachments: 0,
    bytes: 0,
    trashed_bytes: 0,
    workspaces: [],
    disk_free_bytes: 50,
    disk_total_bytes: 100,
  },
  sections: {},
}

describe('issuesOf', () => {
  it('is empty when all is well', () => {
    expect(issuesOf(healthy)).toEqual([])
  })

  it('lists what needs attention, the worker first', () => {
    const issues = issuesOf({
      ...healthy,
      worker: { running: false, workers: [] },
      failed_jobs: [
        { id: 7, task_name: 'x', queue: 'default', attempts: 3, failed_at: null, error: 'boom' },
      ],
      migrations: { current: ['a'], expected: ['b'], up_to_date: false },
      storage: { ...healthy.storage, disk_free_bytes: 5 },
      sections: { embedding_backlog: { error: 'failed' }, other: { pending: 3 } },
    })
    expect(issues.map((issue) => issue.kind)).toEqual([
      'worker',
      'migrationsBehind',
      'failedJobs',
      'diskLow',
      'section',
    ])
  })
})

describe('humanize', () => {
  it('turns a code into words', () => {
    expect(humanize('memory.embed_item')).toBe('Memory embed item')
  })
})
