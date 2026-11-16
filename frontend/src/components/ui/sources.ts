import { Diamond, GitPullRequest, HardDrive, Hash, Mail, Plug, Webhook } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

export const SOURCE_KINDS = [
  'github',
  'jira',
  'webhook',
  'slack',
  'drive',
  'mail',
  'generic',
] as const
export type SourceKind = (typeof SOURCE_KINDS)[number]

interface SourceStyle {
  icon: LucideIcon
  /** Sets --source and --source-soft, read by any child mark. */
  vars: string
}

// Full class names are spelled out so Tailwind can find them.
export const SOURCE_STYLES: Record<SourceKind, SourceStyle> = {
  github: {
    icon: GitPullRequest,
    vars: '[--source:var(--source-github)] [--source-soft:var(--source-github-soft)]',
  },
  jira: {
    icon: Diamond,
    vars: '[--source:var(--source-jira)] [--source-soft:var(--source-jira-soft)]',
  },
  webhook: {
    icon: Webhook,
    vars: '[--source:var(--source-webhook)] [--source-soft:var(--source-webhook-soft)]',
  },
  slack: {
    icon: Hash,
    vars: '[--source:var(--source-slack)] [--source-soft:var(--source-slack-soft)]',
  },
  drive: {
    icon: HardDrive,
    vars: '[--source:var(--source-drive)] [--source-soft:var(--source-drive-soft)]',
  },
  mail: {
    icon: Mail,
    vars: '[--source:var(--source-mail)] [--source-soft:var(--source-mail-soft)]',
  },
  generic: {
    icon: Plug,
    vars: '[--source:var(--source-generic)] [--source-soft:var(--source-generic-soft)]',
  },
}
