import { useQueryClient } from '@tanstack/react-query'
import { FileText, SquareTerminal } from 'lucide-react'
import { createContext, useContext, useLayoutEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { LoadError } from '@/components/LoadError'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { ProjectRefusal } from '@/features/projects/scope'
import type { SkillPerson, SkillSummary } from './api'
import { skillKeys } from './api'

/**
 * The icon of a skill file. Coral is kept for code that will run: a script is
 * the only thing drawn in it, here and in the review.
 */
export function FileGlyph({ script, className }: { script: boolean; className?: string }) {
  const Icon = script ? SquareTerminal : FileText
  return (
    <Icon
      aria-hidden
      className={cn(iconSm, 'shrink-0', script ? 'text-accent-text' : 'text-fg-subtle', className)}
    />
  )
}

/**
 * Whether a changed file is code the proposed version will run: a script it still has.
 * A deleted script is a change to read, never one that runs.
 */
export function runs(change: { script: boolean; status: string }): boolean {
  return change.script && change.status !== 'removed'
}

/** A name, or a quiet placeholder for an account that no longer exists. */
export function usePersonName() {
  const { t } = useTranslation('skills')
  return (person: SkillPerson | null | undefined) => person?.name ?? t('people.gone')
}

/** A dot and a few words: the state of what clients receive, or of what is on its way. */
export function StateMark({
  tone,
  children,
  className,
}: {
  tone: 'published' | 'review' | 'changes' | 'draft' | 'quiet'
  children: ReactNode
  className?: string
}) {
  return (
    <span className={cn('inline-flex min-w-0 items-center gap-1.5', className)}>
      <span
        aria-hidden
        className={cn(
          'size-1.5 shrink-0 rounded-full',
          tone === 'published' && 'bg-secondary',
          tone === 'review' && 'bg-warning',
          tone === 'changes' && 'bg-danger',
          tone === 'draft' && 'border border-fg-subtle',
          tone === 'quiet' && 'bg-fg-disabled',
        )}
      />
      <span className="truncate">{children}</span>
    </span>
  )
}

/** What is on its way for a skill: the open proposal, unproposed changes, or nothing. */
export function useProgress() {
  const { t } = useTranslation('skills')
  const name = usePersonName()
  return (skill: SkillSummary) => {
    const proposal = skill.open_proposal
    if (proposal?.state === 'in_review') {
      return {
        tone: 'review' as const,
        label: t('state.inReview', { number: proposal.number }),
        detail: proposal.reviewer
          ? t('state.reviewer', { name: name(proposal.reviewer) })
          : t('state.anyAdmin'),
      }
    }
    if (proposal?.state === 'changes_requested') {
      return {
        tone: 'changes' as const,
        label: t('state.changesRequested'),
        detail: t('state.onVersion', { number: proposal.number }),
      }
    }
    if (skill.has_unproposed_changes) {
      return {
        tone: 'draft' as const,
        label: t('state.draft'),
        detail: skill.published_number ? t('state.notProposed') : t('state.neverProposed'),
      }
    }
    return { tone: 'quiet' as const, label: t('state.nothing'), detail: '' }
  }
}

const KNOWN = new Set([
  'skill.draft_conflict',
  'skill.content_changed',
  'skill.unseen_files',
  'skill.author_cannot_approve',
  'skill.no_changes',
  'skill.invalid',
  'skill.limit_reached',
  'skill.file_too_large',
  'skill.too_large',
  'skill.too_many_files',
  'skill.file_type_not_allowed',
  'skill.file_path_invalid',
  'skill.file_path_conflict',
  'skill.slug_taken',
  'skill.slug_locked',
  'skill.slug_unportable',
  'skill.widening_confirmation_required',
  'skill.not_in_review',
  'skill.nothing_published',
  'skill.proposal_open',
  'skill.line_out_of_range',
  'auth.session_required',
])

/** A sentence for a skills error: what happened and what to do, else the common message. */
export function useSkillError() {
  const { t } = useTranslation('skills')
  return (error: unknown) => {
    if (error instanceof ApiError && error.code && KNOWN.has(error.code)) {
      return t(`errors.${error.code.replace('.', '_')}` as 'errors.skill_invalid')
    }
    return errorMessage(error)
  }
}

/** Opens a file the browser made, under `name`. */
export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * Set by the skill's layout: a tab whose read is refused calls it, and the whole skill,
 * its name and actions included, gives way to the not found page at once while the skill
 * is read again.
 */
export const SkillRefusal = createContext<(() => void) | null>(null)

/**
 * A read of a skill's tab that failed. Refused or not found means access went away
 * since the skill was opened, or a link names a version that is not there: the skill
 * says not found as a whole, and is read again so a skill gone as a whole says so too.
 */
export function SkillLoadError({
  skillId,
  error,
  onRetry,
  className,
}: {
  skillId: string
  error: unknown
  onRetry: () => void
  className?: string
}) {
  const queryClient = useQueryClient()
  const refuse = useContext(SkillRefusal)
  const gone = isApiError(error, 404) || isApiError(error, 403)
  // Before the browser paints: the name and actions of the skill never show beside it.
  useLayoutEffect(() => {
    if (!gone) return
    if (refuse) refuse()
    else void queryClient.invalidateQueries({ queryKey: skillKeys.skill(skillId) })
  }, [gone, queryClient, refuse, skillId])
  if (gone) return refuse ? null : <NotFoundPage />
  return <LoadError error={error} onRetry={onRetry} className={className} />
}

/** Whether a read was refused, or names something that is not there: both read as not found. */
export function refused(error: unknown): boolean {
  return isApiError(error, 404) || isApiError(error, 403)
}

/**
 * The skills of a project refused to the reader: the project gives way to not found as a
 * whole, before its header, counts or actions show, as for a project that does not exist.
 */
export function ProjectSkillsRefused() {
  const refuse = useContext(ProjectRefusal)
  useLayoutEffect(() => {
    refuse?.()
  }, [refuse])
  return refuse ? null : <NotFoundPage />
}
