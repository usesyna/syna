import type { Schemas } from '@/api/client'
import { dueDay, localDay } from '@/features/home/feed'

export type Task = Schemas['AssignedTask']
export const buckets = ['overdue', 'today', 'week', 'later', 'undated'] as const
export type Bucket = (typeof buckets)[number]

export function dueBucket(day: string | null, today: string): Bucket {
  if (!day) return 'undated'
  if (day < today) return 'overdue'
  if (day === today) return 'today'
  const weekEnd = new Date(today + 'T12:00:00')
  weekEnd.setDate(weekEnd.getDate() + 7)
  return day <= localDay(weekEnd) ? 'week' : 'later'
}

export function groupTasks(rows: Task[], by: 'due' | 'database' | 'workspace', today: string) {
  const groups = new Map<string, Task[]>()
  const ordered = [...rows].sort(
    (a, b) =>
      (dueDay(a) ?? '9999-99-99').localeCompare(dueDay(b) ?? '9999-99-99') ||
      a.title.localeCompare(b.title) ||
      a.id.localeCompare(b.id),
  )
  for (const row of ordered) {
    const key =
      by === 'due'
        ? dueBucket(dueDay(row), today)
        : by === 'database'
          ? row.database_id
          : row.workspace_id
    const group = groups.get(key)
    if (group) group.push(row)
    else groups.set(key, [row])
  }
  if (by === 'due')
    return buckets.flatMap((key) => (groups.has(key) ? [[key, groups.get(key)!] as const] : []))
  return [...groups.entries()]
}
