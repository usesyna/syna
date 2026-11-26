import type { FileBatch, ProjectFile, TypeGroup } from './api'

/** The batches of one calendar day, newest first, as the ledger lists them. */
export interface DayGroup {
  /** The local date, YYYY-MM-DD. */
  key: string
  date: Date
  batches: FileBatch[]
}

function dayKey(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

/** Groups batches (already newest first) by the local day they started on. */
export function groupByDay(batches: readonly FileBatch[]): DayGroup[] {
  const groups: DayGroup[] = []
  for (const batch of batches) {
    const date = new Date(batch.started_at)
    const key = dayKey(date)
    const last = groups.at(-1)
    if (last?.key === key) last.batches.push(batch)
    else groups.push({ key, date, batches: [batch] })
  }
  return groups
}

/** Whole days between a date and now, by the calendar: yesterday is 1 at any hour. */
export function daysAgo(date: Date, now: Date = new Date()): number {
  const start = (value: Date) =>
    new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime()
  return Math.round((start(now) - start(date)) / 86_400_000)
}

/**
 * The heading of a day: "today" and "yesterday" by name with the date beside it,
 * older days by their date, with the year only when it is not this one.
 */
export function dayHeading(
  date: Date,
  language: string,
  now: Date = new Date(),
): { relative: 'today' | 'yesterday' | null; date: string } {
  const formatted = new Intl.DateTimeFormat(language, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: date.getFullYear() === now.getFullYear() ? undefined : 'numeric',
  }).format(date)
  const capitalised = formatted.charAt(0).toLocaleUpperCase(language) + formatted.slice(1)
  const days = daysAgo(date, now)
  return { relative: days === 0 ? 'today' : days === 1 ? 'yesterday' : null, date: capitalised }
}

/** The one kind every file of a batch shares, or null when they differ. */
export function sharedType(files: readonly Pick<ProjectFile, 'type_group'>[]): TypeGroup | null {
  const first = files[0]?.type_group
  if (!first) return null
  return files.every((file) => file.type_group === first) ? first : null
}

/** Where the files of a batch are used, in the words of its second line. */
export type BatchUsage =
  | { kind: 'none' }
  | { kind: 'onePage'; page: { id: string; title: string } }
  | { kind: 'allPages' }
  | { kind: 'some'; used: number; unused: number }

export function batchUsage(batch: FileBatch): BatchUsage {
  if (batch.used_count === 0) return { kind: 'none' }
  if (batch.used_count < batch.file_count) {
    return { kind: 'some', used: batch.used_count, unused: batch.file_count - batch.used_count }
  }
  // Every file is in a page: name it when it is the only one for all of them.
  const page = batch.used_summary_page
  const onlyThatPage =
    !batch.more &&
    page !== null &&
    batch.files.every((file) => file.used_in.count === 1 && file.used_in.first?.id === page.id)
  return onlyThatPage ? { kind: 'onePage', page } : { kind: 'allPages' }
}

/** The batches the ledger opens at first: the newest, and every duplicate upload. */
export function initiallyOpen(batches: readonly FileBatch[]): string[] {
  return batches
    .filter((batch, index) => index === 0 || batch.duplicate_of !== null)
    .map((batch) => batch.id)
}

/** A file's name shortened in the middle, so that its extension stays in view. */
export function middleTruncate(name: string, max: number): string {
  if (name.length <= max) return name
  const dot = name.lastIndexOf('.')
  const tail = dot > 0 && name.length - dot <= 8 ? name.slice(dot - 4) : name.slice(-8)
  return `${name.slice(0, Math.max(1, max - tail.length - 1))}…${tail}`
}
