import { GitMerge, GitPullRequest, GitPullRequestClosed, GitPullRequestDraft } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { PullRequestValue } from '../model/types'

const LOOK = {
  open: { icon: GitPullRequest, tone: 'text-success-text' },
  draft: { icon: GitPullRequestDraft, tone: 'text-fg-subtle' },
  merged: { icon: GitMerge, tone: 'text-source-github' },
  closed: { icon: GitPullRequestClosed, tone: 'text-danger-text' },
}

/** A pull request that names a row: its state, number and title, open in its source. */
export function PullRequestLink({ pull }: { pull: PullRequestValue }) {
  const { t } = useTranslation('databases')
  const { icon: Icon, tone } = LOOK[pull.state]
  const label = `${pull.repository ?? ''}#${pull.number ?? ''} ${pull.title} · ${t(`pulls.state.${pull.state}`)}`
  return (
    <a
      href={pull.url ?? undefined}
      target="_blank"
      rel="noreferrer noopener"
      title={label}
      aria-label={label}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => event.stopPropagation()}
      className="group/pull inline-flex max-w-full min-w-0 items-center gap-1 rounded-xs text-fg focus-visible:shadow-focus focus-visible:outline-none"
    >
      <Icon aria-hidden className={cn('size-3.5 shrink-0', tone)} />
      <span className="shrink-0 text-fg-muted tabular-nums">#{pull.number}</span>
      <span className="truncate underline-offset-2 group-hover/pull:underline">{pull.title}</span>
    </a>
  )
}
