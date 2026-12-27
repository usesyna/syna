import {
  AlertTriangle,
  AtSign,
  BellPlus,
  CalendarClock,
  Check,
  Clock3,
  CornerDownRight,
  Flag,
  KeyRound,
  ListChecks,
  ListTodo,
  MessageSquare,
  Plus,
  TextSearch,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

/*
 * What each kind of notification says. The sentence lives in the strings
 * (`kinds.<kind>`, with `kinds.<kind>_place` when the place is known); a kind
 * the app does not know yet still reads as plain activity.
 */
export const KNOWN = [
  'mention',
  'direct_message',
  'thread_reply',
  'keyword',
  'message',
  'message_reminder',
  'conversation_added',
  'comment_mention',
  'comment_reply',
  'database_reminder',
  'assigned_row_due',
  'invited_assignments',
  'invited_mentions',
  'comment_thread_opened',
  'comment_thread_resolved',
  'claude_code_tasks',
  'page_made_private',
  'scheduled_message_failed',
  'page_verification_expired',
  'page_date',
  'database_form_submission',
  'meeting_prep',
  'automation_paused',
  'access_end',
  'access_requested',
  'content_reported',
  'access_given',
  'access_review',
  'access_review_ended',
  'group_full',
] as const

export type KnownKind = (typeof KNOWN)[number]

export function kindOf(kind: string): KnownKind | 'other' {
  return (KNOWN as readonly string[]).includes(kind) ? (kind as KnownKind) : 'other'
}

const ICONS: Record<KnownKind | 'other', LucideIcon> = {
  mention: AtSign,
  direct_message: MessageSquare,
  thread_reply: CornerDownRight,
  keyword: TextSearch,
  message: MessageSquare,
  message_reminder: BellPlus,
  conversation_added: Plus,
  comment_mention: AtSign,
  comment_reply: CornerDownRight,
  database_reminder: Check,
  assigned_row_due: Clock3,
  invited_assignments: ListTodo,
  invited_mentions: AtSign,
  comment_thread_opened: MessageSquare,
  comment_thread_resolved: Check,
  claude_code_tasks: Plus,
  page_made_private: MessageSquare,
  scheduled_message_failed: AlertTriangle,
  page_verification_expired: Clock3,
  page_date: CalendarClock,
  database_form_submission: Check,
  meeting_prep: CalendarClock,
  automation_paused: AlertTriangle,
  access_end: CalendarClock,
  access_requested: KeyRound,
  content_reported: Flag,
  access_given: KeyRound,
  access_review: ListChecks,
  access_review_ended: ListChecks,
  group_full: AlertTriangle,
  other: MessageSquare,
}

export function KindIcon({ kind, className }: { kind: string; className?: string }) {
  const Icon = ICONS[kindOf(kind)]
  return <Icon aria-hidden className={className} />
}

/** What stopped or failed needs the person; the rest only inform them. */
export const isProblem = (kind: string): boolean =>
  kind === 'scheduled_message_failed' || kind === 'automation_paused'
