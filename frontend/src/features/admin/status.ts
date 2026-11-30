import type { Schemas } from '@/api/client'

export type InstanceStatus = Schemas['InstanceStatus']

export type Issue =
  | { kind: 'worker' }
  | { kind: 'failedJobs'; count: number }
  | { kind: 'migrationsBehind' }
  | { kind: 'migrationsUnknown' }
  | { kind: 'diskLow'; freeRatio: number }
  | { kind: 'section'; name: string }

/** Below this share of free disk the status page asks for attention. */
export const LOW_DISK_RATIO = 0.1

/** What needs the operator's attention, most urgent first. Empty when all is well. */
export function issuesOf(status: InstanceStatus): Issue[] {
  const issues: Issue[] = []
  if (!status.worker.running) issues.push({ kind: 'worker' })
  if (status.migrations.up_to_date === false) issues.push({ kind: 'migrationsBehind' })
  if (status.failed_jobs.length > 0) {
    issues.push({ kind: 'failedJobs', count: status.failed_jobs.length })
  }
  const { disk_free_bytes: free, disk_total_bytes: total } = status.storage
  if (free !== null && total) {
    const freeRatio = free / total
    if (freeRatio < LOW_DISK_RATIO) issues.push({ kind: 'diskLow', freeRatio })
  }
  for (const [name, value] of Object.entries(status.sections)) {
    if (value && typeof value === 'object' && 'error' in value)
      issues.push({ kind: 'section', name })
  }
  if (status.migrations.up_to_date === null) issues.push({ kind: 'migrationsUnknown' })
  return issues
}

/** "memory.embed_item" → "Memory embed item": task and section names as words. */
export function humanize(name: string): string {
  const words = name.replace(/[._]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** The per workspace usage; an older server, during an upgrade, does not send it. */
export function workspacesOf(
  storage: InstanceStatus['storage'],
): InstanceStatus['storage']['workspaces'] {
  return (storage as { workspaces?: InstanceStatus['storage']['workspaces'] }).workspaces ?? []
}
