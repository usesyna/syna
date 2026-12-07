import { Check, MessageSquareReply, SquareTerminal, Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { isAdminRole, useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEdit } from '@/features/pages/roles'
import { fullDate } from '@/features/pages/time'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import type { Decision, SkillComment, SkillReview, SkillReviewFile } from './api'
import {
  useAddComment,
  useDecide,
  useDeleteComment,
  useMarkSeen,
  useSkillReview,
  useWithdraw,
} from './api'
import { FileDiff, LooseComments } from './FileDiff'
import { FileGlyph, runs, SkillLoadError, usePersonName, useSkillError } from './parts'
import { skillPaths } from './paths'
import { useSkillScope } from './SkillLayout'

/** `…/skills/:skillId/review`: the open proposal, file by file, scripts first. */
export function SkillReviewPage() {
  const { t } = useTranslation('skills')
  const { skill, workspace, project } = useSkillScope()
  const proposal = skill.open_proposal
  const review = useSkillReview(proposal?.id)

  if (!proposal) {
    return (
      <div className="px-4 pt-8 sm:px-8">
        <EmptyState
          title={t('review.none')}
          description={t('review.noneBody')}
          actions={
            <Button asChild>
              <Link to={skillPaths.versions(workspace.slug, project.slug, skill.id)}>
                {t('tabs.versions')}
              </Link>
            </Button>
          }
        />
      </div>
    )
  }
  if (review.isPending) {
    return (
      <div aria-busy className="grid gap-3 px-4 pt-6 sm:px-8">
        <span className="sr-only">{t('review.loading')}</span>
        <Skeleton className="h-6 w-60" />
        <Skeleton className="h-4 w-96 max-w-full" />
        <Skeleton className="mt-4 h-64 w-full max-w-260" />
      </div>
    )
  }
  if (review.isError)
    return <SkillLoadError skillId={skill.id} error={review.error} onRetry={review.refetch} />
  return (
    <ReviewBody
      key={`${review.data.version.id}:${review.data.version.revision}`}
      review={review.data}
    />
  )
}

function ReviewBody({ review }: { review: SkillReview }) {
  const { t, i18n } = useTranslation('skills')
  const { skill, workspace, project } = useSkillScope()
  const me = useMe().data?.user.id
  const name = usePersonName()
  const toast = useToast()
  const navigate = useNavigate()
  const skillError = useSkillError()
  const version = review.version
  const language = i18n.resolvedLanguage ?? 'en'
  const [selected, setSelected] = useState(review.files[0]?.path ?? null)
  const [tried, setTried] = useState(false)
  // A change request always tells the authors what to change, written in its dialog.
  const [asking, setAsking] = useState(false)
  const seen = useMarkSeen(version.id)
  const addComment = useAddComment(version.id)
  const deleteComment = useDeleteComment(version.id)
  const decide = useDecide(version.id)
  const withdraw = useWithdraw(version.id)
  const open = version.state === 'in_review' || version.state === 'changes_requested'
  const inReview = version.state === 'in_review'
  // Scripts the approved version will run: a deleted one is read like any other change.
  const scripts = review.files.filter(runs)
  const current = review.files.find((file) => file.path === selected) ?? review.files[0]
  const seenCount = review.files.filter((file) => file.seen).length
  const author = review.blockers.includes('author')
  // Withdrawing and commenting are writes: a viewer reads the review only.
  const writer = open && canEdit(skill.role)
  const canWithdraw = writer && (author || isAdminRole(skill.role))
  const reviewer = isAdminRole(skill.role) && !author
  const removeComment = writer
    ? (comment: SkillComment) =>
        deleteComment.mutate(comment.id, {
          onError: (error) => toast({ tone: 'error', title: skillError(error) }),
        })
    : undefined

  const toggleSeen = (file: SkillReviewFile) =>
    seen.mutate(
      { path: file.path, sha256: file.sha256, old_sha256: file.old_sha256, seen: !file.seen },
      { onError: (error) => toast({ tone: 'error', title: skillError(error) }) },
    )

  // Once decided the proposal closes and this page goes with it: follow up on the promise,
  // which settles after the skill was read again.
  const send = (decision: Decision, text = ''): Promise<boolean> =>
    decide.mutateAsync({ decision, contentHash: version.content_hash, note: text.trim() }).then(
      () => {
        if (decision === 'approve') {
          toast({
            title: t('review.approved', { number: version.number }),
            description: t('review.approvedBody'),
          })
          void navigate(skillPaths.versions(workspace.slug, project.slug, skill.id))
        } else {
          toast({ title: t('review.changesSent') })
        }
        return true
      },
      () => false,
    )

  // The buttons of the bar and their keys: approving when blocked only says why, as the
  // button does, and a change request always starts in its dialog.
  const approve = () => {
    setTried(true)
    if (review.can_approve) void send('approve')
  }
  const requestChanges = () => setAsking(true)

  // J and K move between the files, V marks the open one as read, A approves and R asks
  // for changes: never while typing, in a dialog or a menu, nor while a decision is sent.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (
        target?.isContentEditable ||
        target?.closest(
          'input, textarea, select, [role=dialog], [role=menu], [role=listbox], [contenteditable=true]',
        )
      )
        return
      if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
      if (event.defaultPrevented || asking) return
      const key = event.key.toLowerCase()
      if ((key === 'j' || key === 'k') && current) {
        const next = review.files[review.files.indexOf(current) + (key === 'j' ? 1 : -1)]
        if (next) {
          event.preventDefault()
          setSelected(next.path)
        }
      } else if (key === 'v' && current && reviewer && inReview) {
        event.preventDefault()
        toggleSeen(current)
      } else if ((key === 'a' || (key === 'r' && reviewer)) && inReview) {
        event.preventDefault()
        if (event.repeat || decide.isPending) return
        if (key === 'a') approve()
        else requestChanges()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const approveReason = review.can_approve ? null : blockerText(review, t)
  // The bar fixed at the bottom of a phone stays short: a count, the paths are in the list.
  const shortReason =
    approveReason && blockerOf(review) === 'unseen_files'
      ? t('review.blockers.unseen_count', { count: review.unseen.length })
      : null

  return (
    <div>
      <div className="px-4 pt-6 pb-8 sm:px-8">
        <div className="max-w-260">
          <header>
            <p className="text-sm text-fg-subtle">
              {t(`review.state.${version.state}` as 'review.state.in_review')}
              {version.revision > 1
                ? ` · ${t('review.revision', { revision: version.revision })}`
                : ''}
            </p>
            <h2 className="mt-1 font-display text-2xl leading-tight font-bold tracking-display">
              {version.rollback_of_number
                ? t('review.rollbackTitle', {
                    number: version.number,
                    of: version.rollback_of_number,
                  })
                : t('review.title', { number: version.number })}
            </h2>
            <p className="mt-2 text-sm text-fg-muted">
              {t('review.proposedBy', {
                name: name(version.proposed_by),
                date: fullDate(version.proposed_at, language),
              })}
              {' · '}
              {version.base_number
                ? t('review.comparedWith', { number: version.base_number })
                : t('review.comparedWithNothing')}
              {' · '}
              {version.reviewer
                ? version.reviewer.user_id === me
                  ? t('review.reviewerYou')
                  : t('review.reviewer', { name: name(version.reviewer) })
                : t('review.anyAdmin')}
            </p>
            {version.note ? (
              <blockquote className="mt-3 max-w-(--measure) border-l-2 border-border-strong pl-3 text-sm whitespace-pre-wrap text-fg">
                <span className="block text-xs text-fg-subtle">
                  {t('review.noteFrom', { name: name(version.proposed_by) })}
                </span>
                {version.note}
              </blockquote>
            ) : null}
            {version.state === 'changes_requested' ? (
              <div className="mt-4 max-w-(--measure) rounded-md border border-border bg-subtle px-4 py-3 text-sm">
                <p className="font-semibold text-danger-text">
                  {t('review.changesRequestedBy', { name: name(version.decided_by) })}
                </p>
                {version.decision_note ? (
                  <p className="mt-1 whitespace-pre-wrap">{version.decision_note}</p>
                ) : null}
                <Button asChild size="sm" className="mt-3">
                  <Link to={skillPaths.skill(workspace.slug, project.slug, skill.id)}>
                    {t('review.reviseDraft')}
                  </Link>
                </Button>
              </div>
            ) : null}
          </header>

          <p className="mt-6 flex flex-wrap gap-x-3 gap-y-1 border-t border-border pt-4 text-sm text-fg-muted">
            <span className="font-semibold text-fg">
              {t('review.changed', { count: review.files.length })}
            </span>
            {review.base_name !== null && review.base_name !== review.name ? (
              <span className="font-semibold text-fg">
                {t('review.renamed', { from: review.base_name, to: review.name })}
              </span>
            ) : review.base_name === null ? (
              <span>{t('review.named', { name: review.name })}</span>
            ) : null}
            {scripts.length ? (
              <span>{t('review.scriptCount', { count: scripts.length })}</span>
            ) : null}
            {review.unchanged.length ? (
              <span className="min-w-0 truncate">
                {t('review.unchangedFiles', { files: review.unchanged.join(', ') })}
              </span>
            ) : null}
          </p>

          {scripts.length ? <ScriptCallout scripts={scripts} /> : null}

          <div className="mt-5 grid gap-6 md:grid-cols-[18rem_minmax(0,1fr)]">
            <aside className="grid min-w-0 content-start gap-4">
              <nav aria-label={t('review.files')}>
                <h3 className="mb-2 text-xs font-semibold text-fg-subtle">
                  {t('review.filesCount', { count: review.files.length })}
                </h3>
                <ul className="grid gap-0.5 max-md:max-h-56 max-md:overflow-y-auto">
                  {review.files.map((file) => (
                    <li key={file.path} className="flex items-center gap-1">
                      <button
                        type="button"
                        aria-current={current?.path === file.path ? 'true' : undefined}
                        onClick={() => setSelected(file.path)}
                        className={cn(
                          'flex min-w-0 flex-1 items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none',
                          current?.path === file.path && 'bg-glass-active font-semibold',
                        )}
                      >
                        <FileGlyph script={runs(file)} />
                        <span className="min-w-0 flex-1 truncate font-mono text-[0.8125rem]">
                          {file.path}
                        </span>
                        <span className="shrink-0 text-xs tabular-nums">
                          <span className="text-success-text">+{file.added}</span>{' '}
                          <span className="text-danger-text">−{file.removed}</span>
                        </span>
                      </button>
                      {file.seen ? (
                        <Check
                          aria-label={t('review.seenMark')}
                          className="size-4 shrink-0 text-success-text"
                        />
                      ) : (
                        <span className="size-4 shrink-0" />
                      )}
                    </li>
                  ))}
                </ul>
              </nav>
              <p className="flex flex-wrap items-center gap-1.5 text-xs text-fg-subtle max-md:hidden">
                <Kbd>J</Kbd>
                <Kbd>K</Kbd>
                {t('review.keysFiles')}
                {reviewer && inReview ? (
                  <>
                    <Kbd>V</Kbd>
                    {t('review.keysSeen')}
                    <Kbd>A</Kbd>
                    {t('review.keysApprove')}
                    <Kbd>R</Kbd>
                    {t('review.keysChanges')}
                  </>
                ) : null}
              </p>
            </aside>
            <div className="min-w-0">
              {current ? (
                <FileDiff
                  key={current.path}
                  change={current}
                  aside={
                    reviewer && inReview ? (
                      <Checkbox
                        label={t('review.seen')}
                        checked={current.seen}
                        disabled={seen.isPending}
                        onCheckedChange={() => toggleSeen(current)}
                        className="rounded-sm border border-border-strong bg-raised px-2 py-1 text-sm"
                      />
                    ) : current.seen ? (
                      <span className="text-xs text-success-text">{t('review.seenMark')}</span>
                    ) : null
                  }
                  commenting={{
                    comments: review.comments.filter((comment) => comment.path === current.path),
                    revision: version.revision,
                    onComment: writer
                      ? (line, body) =>
                          addComment.mutateAsync(
                            { revision: version.revision, path: current.path, line, body },
                            {
                              onError: (error) =>
                                toast({ tone: 'error', title: skillError(error) }),
                            },
                          )
                      : null,
                    onDelete: removeComment,
                    myId: me,
                  }}
                />
              ) : (
                <p className="text-sm text-fg-muted">{t('review.noFiles')}</p>
              )}
              <LooseComments
                comments={review.comments.filter(
                  (comment) => !review.files.some((file) => file.path === comment.path),
                )}
                commenting={{
                  comments: [],
                  revision: version.revision,
                  onComment: null,
                  onDelete: removeComment,
                  myId: me,
                }}
              />
            </div>
          </div>
        </div>
      </div>
      {open ? (
        <DecisionBar
          review={review}
          seenCount={seenCount}
          tried={tried}
          reason={approveReason}
          shortReason={shortReason}
          pending={decide.isPending ? (decide.variables?.decision ?? null) : null}
          error={decide.error ? skillError(decide.error) : null}
          reviewer={reviewer}
          onApprove={approve}
          onRequestChanges={requestChanges}
          withdraw={
            canWithdraw ? (
              <Button
                variant="ghost"
                loading={withdraw.isPending}
                onClick={() =>
                  withdraw.mutateAsync().then(
                    () => {
                      toast({ title: t('review.withdrawn', { number: version.number }) })
                      void navigate(skillPaths.skill(workspace.slug, project.slug, skill.id))
                    },
                    (error: unknown) => toast({ tone: 'error', title: skillError(error) }),
                  )
                }
              >
                <Undo2 aria-hidden />
                {t('review.withdraw')}
              </Button>
            ) : null
          }
        />
      ) : null}
      {asking ? (
        <ChangesDialog
          number={version.number}
          pending={decide.isPending}
          error={decide.error ? skillError(decide.error) : null}
          onSend={(text) =>
            void send('request-changes', text).then((sent) => {
              if (sent) setAsking(false)
            })
          }
          onClose={() => setAsking(false)}
        />
      ) : null}
    </div>
  )
}

const BLOCKERS = ['not_open', 'author', 'not_admin', 'browser_session_required', 'unseen_files']

/** The blocker said to the reviewer: the first of them in this order. */
function blockerOf(review: SkillReview): string | null {
  return BLOCKERS.find((blocker) => review.blockers.includes(blocker)) ?? null
}

function blockerText(review: SkillReview, t: ReturnType<typeof useTranslation<'skills'>>['t']) {
  switch (blockerOf(review)) {
    case 'not_open':
      return t('review.blockers.not_open')
    case 'author':
      return review.needs_another_admin
        ? t('review.blockers.authorAlone')
        : t('review.blockers.author')
    case 'not_admin':
      return t('review.blockers.not_admin')
    case 'browser_session_required':
      return t('review.blockers.browser_session_required')
    case 'unseen_files':
      return t('review.blockers.unseen_files', { files: review.unseen.join(', ') })
    default:
      return null
  }
}

function ScriptCallout({ scripts }: { scripts: SkillReviewFile[] }) {
  const { t } = useTranslation('skills')
  const network = scripts.filter((file) => file.hints.some((hint) => hint.kind === 'network'))
  const programs = scripts.filter((file) => file.hints.some((hint) => hint.kind === 'programs'))
  return (
    <section
      aria-label={t('review.scriptsLabel')}
      className="mt-4 flex gap-3 rounded-md border border-[color-mix(in_srgb,var(--color-accent)_45%,transparent)] border-l-[3px] border-l-accent bg-accent-soft px-4 py-3 text-sm"
    >
      <SquareTerminal aria-hidden className="mt-0.5 size-4 shrink-0 text-accent-text" />
      <div className="grid gap-1">
        <p className="font-semibold text-fg">
          {t('review.scriptsTitle', { count: scripts.length })}
        </p>
        <p className="text-fg-muted">{t('review.scriptsBody')}</p>
        {network.length ? (
          <p className="text-fg-muted">
            {t('review.scriptsNetwork', { files: network.map((file) => file.path).join(', ') })}
          </p>
        ) : null}
        {programs.length ? (
          <p className="text-fg-muted">
            {t('review.scriptsPrograms', { files: programs.map((file) => file.path).join(', ') })}
          </p>
        ) : null}
      </div>
    </section>
  )
}

/**
 * The decision, pinned at the bottom of the review: how many files are read, why approving
 * is not possible yet, and the buttons with their keys.
 */
function DecisionBar({
  review,
  seenCount,
  tried,
  reason,
  shortReason,
  pending,
  error,
  reviewer,
  onApprove,
  onRequestChanges,
  withdraw,
}: {
  review: SkillReview
  seenCount: number
  tried: boolean
  reason: string | null
  shortReason: string | null
  pending: Decision | null
  error: string | null
  reviewer: boolean
  onApprove: () => void
  onRequestChanges: () => void
  withdraw: ReactNode
}) {
  const { t } = useTranslation('skills')
  const total = review.files.length
  const inReview = review.version.state === 'in_review'
  return (
    <section
      aria-labelledby="skill-decision"
      className="glass-bar sticky bottom-0 z-(--z-bar) border-t border-border px-4 pt-2.5 pb-[calc(var(--spacing)*2.5+env(safe-area-inset-bottom))] sm:px-8"
    >
      <div className="flex max-w-260 flex-wrap items-center gap-x-3 gap-y-2">
        <h3 id="skill-decision" className="sr-only">
          {t('review.decision')}
        </h3>
        <div className="grid min-w-0 flex-1 basis-64 gap-1 text-sm max-md:basis-full">
          <p className="flex items-center gap-2 text-fg-muted">
            <span aria-hidden className="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-muted">
              <span
                className="block h-full bg-secondary transition-[width]"
                style={{ width: `${total ? (seenCount / total) * 100 : 100}%` }}
              />
            </span>
            {t('review.seenProgress', { seen: seenCount, total })}
          </p>
          {reason ? (
            <p
              id="skill-approve-reason"
              className={cn('text-xs', tried ? 'text-danger-text' : 'text-fg-subtle')}
            >
              <span className={cn(shortReason && 'max-md:hidden')}>{reason}</span>
              {shortReason ? <span className="md:hidden">{shortReason}</span> : null}
            </p>
          ) : null}
        </div>
        {withdraw}
        {inReview && reviewer ? (
          <Button
            loading={pending === 'request-changes'}
            onClick={onRequestChanges}
            aria-keyshortcuts="R"
            className="max-md:flex-1"
          >
            <MessageSquareReply aria-hidden />
            {t('review.requestChanges')}
            <Kbd aria-hidden className="max-md:hidden">
              R
            </Kbd>
          </Button>
        ) : null}
        {inReview ? (
          <Button
            variant="primary"
            aria-disabled={!review.can_approve || undefined}
            loading={pending === 'approve'}
            onClick={onApprove}
            aria-describedby={reason ? 'skill-approve-reason' : undefined}
            aria-keyshortcuts="A"
            className="max-md:flex-1"
          >
            <Check aria-hidden />
            {t('review.approve', { number: review.version.number })}
            <Kbd
              aria-hidden
              tone={review.can_approve ? 'inverse' : 'default'}
              className="max-md:hidden"
            >
              A
            </Kbd>
          </Button>
        ) : null}
        {error ? (
          <div className="basis-full">
            <FormAlert>{error}</FormAlert>
          </div>
        ) : null}
      </div>
    </section>
  )
}

/**
 * What the authors have to change, required before a change request goes. Written here
 * and sent from here only: a cancelled note is gone, never sent by a later tap.
 */
function ChangesDialog({
  number,
  pending,
  error,
  onSend,
  onClose,
}: {
  number: number
  pending: boolean
  error: string | null
  onSend: (note: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation('skills')
  const [note, setNote] = useState('')
  const [missing, setMissing] = useState(false)
  return (
    <Dialog open onOpenChange={(open) => (open || pending ? undefined : onClose())}>
      <DialogContent className="w-130">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!note.trim()) {
              setMissing(true)
              return
            }
            onSend(note)
          }}
        >
          <DialogHeader title={t('review.changes.title')} />
          <DialogBody className="grid gap-4">
            <DialogDescription>{t('review.changes.lead', { number })}</DialogDescription>
            <FormField
              label={t('review.changes.label')}
              help={t('review.changes.help')}
              error={missing ? t('review.changes.required') : null}
            >
              <Textarea
                autoFocus
                rows={4}
                value={note}
                maxLength={4000}
                placeholder={t('review.changes.placeholder')}
                onChange={(event) => {
                  setNote(event.target.value)
                  setMissing(false)
                }}
              />
            </FormField>
            {error ? <FormAlert>{error}</FormAlert> : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" disabled={pending}>
                {t('actions.cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={pending}>
              {t('review.requestChanges')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
