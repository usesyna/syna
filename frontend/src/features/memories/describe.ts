/** Plain-language descriptions of memory items: where they come from and what they are. */
import {
  BookOpen,
  Bot,
  CalendarDays,
  Diamond,
  FileText,
  GitPullRequest,
  Hash,
  Lightbulb,
  ListTodo,
  MessagesSquare,
  Mic,
  PenLine,
  Plug,
  Send,
  SquareKanban,
  Upload,
  Webhook,
  Workflow,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { SOURCE_STYLES } from '@/components/ui/sources'
import type { SourceKind } from '@/components/ui/sources'

interface SourceInfo {
  /** A product name, shown as is in every language. */
  brand?: string
  /** Otherwise a key under `source.` of the memories namespace. */
  key?:
    | 'ingest'
    | 'manual'
    | 'mcp'
    | 'page'
    | 'automation'
    | 'transcripts'
    | 'conversations'
    | 'upload'
    | 'other'
  icon: LucideIcon
  /** The hue of its marks. */
  hue: SourceKind
}

const SOURCES: Record<string, SourceInfo> = {
  jira: { brand: 'Jira', icon: Diamond, hue: 'jira' },
  github: { brand: 'GitHub', icon: GitPullRequest, hue: 'github' },
  confluence: { brand: 'Confluence', icon: BookOpen, hue: 'jira' },
  linear: { brand: 'Linear', icon: ListTodo, hue: 'generic' },
  youtrack: { brand: 'YouTrack', icon: SquareKanban, hue: 'generic' },
  slack: { brand: 'Slack', icon: Hash, hue: 'slack' },
  google_calendar: { brand: 'Google Calendar', icon: CalendarDays, hue: 'generic' },
  webhook: { brand: 'Webhook', icon: Webhook, hue: 'webhook' },
  transcripts: { key: 'transcripts', icon: Mic, hue: 'generic' },
  messaging: { key: 'conversations', icon: MessagesSquare, hue: 'generic' },
  ingest: { key: 'ingest', icon: Send, hue: 'generic' },
  manual: { key: 'manual', icon: PenLine, hue: 'generic' },
  upload: { key: 'upload', icon: Upload, hue: 'generic' },
  mcp: { key: 'mcp', icon: Bot, hue: 'generic' },
  page: { key: 'page', icon: FileText, hue: 'generic' },
  automation: { key: 'automation', icon: Workflow, hue: 'generic' },
}

/** The sources offered in the source filter, in this order. */
export const SOURCE_FILTERS = [
  'manual',
  'upload',
  'page',
  'jira',
  'github',
  'confluence',
  'linear',
  'youtrack',
  'slack',
  'messaging',
  'transcripts',
  'webhook',
  'ingest',
  'mcp',
] as const

export function sourceInfo(sourceType: string): SourceInfo {
  return SOURCES[sourceType] ?? { key: 'other', icon: Plug, hue: 'generic' }
}

/** Sets --source for the marks of a source. */
export function sourceVars(sourceType: string): string {
  return SOURCE_STYLES[sourceInfo(sourceType).hue].vars
}

/** The glyph of an item: a fact is a fact wherever it comes from. */
export function itemIcon(item: { kind?: string | null; source_type?: string | null }): LucideIcon {
  if (item.kind === 'fact') return Lightbulb
  return sourceInfo(item.source_type ?? '').icon
}

const ITEM_TYPES = new Set([
  'note',
  'issue',
  'pull_request',
  'comment',
  'message',
  'document',
  'page',
  'file',
  'transcript',
  'event',
  'fact',
  'commit',
  'release',
  'thread',
  'messages',
])

/** A key under `type.` for the item type, or null to show the raw type. */
export function itemTypeKey(itemType: string): string | null {
  return ITEM_TYPES.has(itemType) ? itemType : null
}

/** Markdown reduced to readable text, for excerpts and matching. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/<[^>]*>/g, ' ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[`*_~]+/g, '')
    .replace(/[>#|]+/g, ' ')
    .replace(/(^|\s)(?:[-+]|\d+\.)(?=\s)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

/** What to call an item: its title, or the start of its text when it has none. */
export function itemLabel(item: { title?: string | null; excerpt?: string | null }): string {
  if (item.title?.trim()) return item.title.trim()
  const text = plainText(item.excerpt ?? '')
  return text.length > 80 ? `${text.slice(0, 79).trimEnd()}…` : text
}

export type ProvenanceKind =
  | 'imported'
  | 'ingested'
  | 'uploaded'
  | 'written'
  | 'extracted'
  | 'mirrored'
  | 'agent'
  | 'automation'

/** How an item got into the memory, to choose the sentence that says so. */
export function provenanceKind(item: {
  kind: string
  source_type: string
  connection_id: string | null
  origin?: string | null
}): ProvenanceKind {
  if (item.kind === 'page') return 'mirrored'
  if (item.kind === 'fact') return item.origin === 'auto' ? 'extracted' : 'written'
  if (item.connection_id) return 'imported'
  if (item.source_type === 'manual') return 'written'
  if (item.source_type === 'mcp') return 'agent'
  if (item.source_type === 'automation') return 'automation'
  if (item.source_type === 'upload') return 'uploaded'
  return 'ingested'
}

/** Days between deletion and the purge, from the dates the trash gives. */
export function retentionDays(item: { trashed_at: string | null; purge_at: string | null }) {
  if (!item.trashed_at || !item.purge_at) return null
  const ms = new Date(item.purge_at).getTime() - new Date(item.trashed_at).getTime()
  return Math.round(ms / 86_400_000)
}

/** The parts of a line of details, each said once: a page from Pages reads "Page · Project". */
export function metaParts(parts: (string | null | undefined)[]): string[] {
  return parts
    .filter((part): part is string => Boolean(part))
    .filter((part, index, all) => all.indexOf(part) === index)
}
