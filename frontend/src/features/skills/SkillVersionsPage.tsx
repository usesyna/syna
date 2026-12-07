import { ArrowRight, CirclePause, GitCompareArrows, History } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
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
import { Select, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEditIn } from '@/features/pages/roles'
import { fullDate } from '@/features/pages/time'
import { useToast } from '@/lib/toast'
import type { SkillVersionSummary } from './api'
import { useRollback, useSkillDiff, useSkillVersions, useSuspend } from './api'
import { FileDiff } from './FileDiff'
import { runs, SkillLoadError, StateMark, usePersonName, useSkillError } from './parts'
import { skillPaths } from './paths'
import { useSkillScope } from './SkillLayout'

const DRAFT = 'draft'

/** `…/skills/:skillId/versions`: every version, any two compared, rollback and suspension. */
export function SkillVersionsPage() {
  const { t } = useTranslation('skills')
  const { skill } = useSkillScope()
  const versions = useSkillVersions(skill.id)
  const [params, setParams] = useSearchParams()
  const from = params.get('from')
  const to = params.get('to')
  const [rollingBack, setRollingBack] = useState<SkillVersionSummary | null>(null)
  const [suspending, setSuspending] = useState(false)
  const suspend = useSuspend(skill.id)
  const toast = useToast()

  if (versions.isPending) {
    return (
      <div aria-busy className="grid max-w-260 gap-3 px-4 pt-6 sm:px-8">
        <span className="sr-only">{t('versions.loading')}</span>
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </div>
    )
  }
  if (versions.isError)
    return <SkillLoadError skillId={skill.id} error={versions.error} onRetry={versions.refetch} />
  const list = versions.data
  const compare = (fromId: string | null, toId: string | null) => {
    const next = new URLSearchParams()
    if (fromId) next.set('from', fromId)
    next.set('to', toId ?? DRAFT)
    setParams(next)
  }

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-260">
        {list.length === 0 ? (
          <EmptyState title={t('versions.none')} description={t('versions.noneBody')} />
        ) : (
          <>
            <CompareBar
              key={`${from ?? ''}:${to ?? ''}`}
              versions={list}
              from={from}
              to={to}
              onCompare={compare}
              onClear={() => setParams(new URLSearchParams())}
            />
            {to ? (
              <Comparison from={from} to={to === DRAFT ? null : to} versions={list} />
            ) : (
              <VersionList
                versions={list}
                onCompare={(version) => {
                  const older = list.find(
                    (item) => item.number < version.number && item.state === 'approved',
                  )
                  compare(older?.id ?? null, version.id)
                }}
                onRollback={setRollingBack}
                onSuspend={() => setSuspending(true)}
              />
            )}
          </>
        )}
      </div>
      {rollingBack ? (
        <RollbackDialog
          version={rollingBack}
          onClose={() => setRollingBack(null)}
          onSuspend={() => setSuspending(true)}
        />
      ) : null}
      <ConfirmDialog
        open={suspending}
        onOpenChange={setSuspending}
        title={t('versions.suspendTitle', { number: skill.published_number ?? '' })}
        confirmLabel={t('versions.suspend')}
        destructive
        pending={suspend.isPending}
        error={suspend.error}
        onConfirm={() =>
          suspend.mutate(undefined, {
            onSuccess: () => {
              setSuspending(false)
              toast({ title: t('versions.suspended') })
            },
          })
        }
      >
        <p>{t('versions.suspendBody')}</p>
        <p>{t('versions.suspendAfter')}</p>
      </ConfirmDialog>
    </div>
  )
}

function versionState(version: SkillVersionSummary) {
  if (version.published) return { tone: 'published' as const, key: 'published' as const }
  if (version.suspended_at) return { tone: 'changes' as const, key: 'suspended' as const }
  if (version.state === 'approved') return { tone: 'quiet' as const, key: 'retired' as const }
  if (version.state === 'in_review') return { tone: 'review' as const, key: 'in_review' as const }
  if (version.state === 'changes_requested') {
    return { tone: 'changes' as const, key: 'changes_requested' as const }
  }
  return { tone: 'quiet' as const, key: 'withdrawn' as const }
}

function VersionList({
  versions,
  onCompare,
  onRollback,
  onSuspend,
}: {
  versions: SkillVersionSummary[]
  onCompare: (version: SkillVersionSummary) => void
  onRollback: (version: SkillVersionSummary) => void
  onSuspend: () => void
}) {
  const { t, i18n } = useTranslation('skills')
  const { skill, project, workspace } = useSkillScope()
  const name = usePersonName()
  const language = i18n.resolvedLanguage ?? 'en'
  const editor = canEditIn(project) && !skill.trashed_at
  const admin = isAdminRole(project.role) && !skill.trashed_at
  return (
    <ol aria-label={t('versions.history')} className="mt-6 border-t border-border">
      {versions.map((version) => {
        const state = versionState(version)
        const open = version.state === 'in_review' || version.state === 'changes_requested'
        return (
          <li
            key={version.id}
            className="grid gap-2 border-b border-border py-4 sm:grid-cols-[4rem_minmax(0,1fr)_auto] sm:gap-x-4"
          >
            <span className="font-display text-lg font-bold tabular-nums">
              {t('state.version', { number: version.number })}
            </span>
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <StateMark
                  tone={state.tone}
                  className={
                    state.key === 'published' ? 'font-semibold text-secondary-text' : 'text-sm'
                  }
                >
                  {t(`versions.state.${state.key}`)}
                </StateMark>
                {version.rollback_of_number ? (
                  <span className="text-sm text-fg-subtle">
                    {t('versions.bringsBack', { number: version.rollback_of_number })}
                  </span>
                ) : null}
              </p>
              {version.note ? (
                <p className="mt-1 text-sm whitespace-pre-wrap text-fg">{version.note}</p>
              ) : null}
              {version.decision_note ? (
                <blockquote className="mt-2 max-w-(--measure) border-l-2 border-border-strong pl-3 text-sm whitespace-pre-wrap text-fg">
                  <span className="block text-xs text-fg-subtle">
                    {/* Withdrawn, it names who withdrew it, not who wrote the note. */}
                    {version.state === 'withdrawn'
                      ? t('versions.decisionNoteNameless')
                      : t('versions.decisionNote', { name: name(version.decided_by) })}
                  </span>
                  {version.decision_note}
                </blockquote>
              ) : null}
              <p className="mt-1 text-xs text-fg-subtle">
                {t('versions.proposed', {
                  name: name(version.proposed_by),
                  date: fullDate(version.proposed_at, language),
                })}
                {version.state === 'approved' && version.decided_at
                  ? ` · ${t('versions.approvedBy', {
                      name: name(version.decided_by),
                      date: fullDate(version.decided_at, language),
                    })}`
                  : ''}
                {version.suspended_at
                  ? ` · ${t('versions.suspendedBy', {
                      name: name(version.suspended_by),
                      date: fullDate(version.suspended_at, language),
                    })}`
                  : ''}
                {' · '}
                <code className="font-mono" title={version.content_hash}>
                  {version.content_hash.slice(0, 7)}
                </code>
              </p>
            </div>
            <div className="flex flex-wrap items-start gap-2">
              <Button size="sm" variant="ghost" onClick={() => onCompare(version)}>
                <GitCompareArrows aria-hidden />
                {t('versions.compareThis')}
              </Button>
              {open ? (
                <Button asChild size="sm" variant="ghost">
                  <Link to={skillPaths.review(workspace.slug, project.slug, skill.id)}>
                    {t('versions.openReview')}
                  </Link>
                </Button>
              ) : null}
              {version.published && admin ? (
                <Button size="sm" onClick={onSuspend}>
                  <CirclePause aria-hidden />
                  {t('versions.suspend')}
                </Button>
              ) : null}
              {version.state === 'approved' && !version.published && editor ? (
                <Button
                  size="sm"
                  disabled={Boolean(skill.open_proposal)}
                  title={skill.open_proposal ? t('versions.rollbackBlocked') : undefined}
                  onClick={() => onRollback(version)}
                >
                  <History aria-hidden />
                  {t('versions.rollback')}
                </Button>
              ) : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function CompareBar({
  versions,
  from,
  to,
  onCompare,
  onClear,
}: {
  versions: SkillVersionSummary[]
  from: string | null
  to: string | null
  onCompare: (from: string | null, to: string | null) => void
  onClear: () => void
}) {
  const { t } = useTranslation('skills')
  const [left, setLeft] = useState(from ?? '')
  const [right, setRight] = useState(to ?? DRAFT)
  const label = (version: SkillVersionSummary) =>
    version.published
      ? t('versions.optionPublished', { number: version.number })
      : t('state.version', { number: version.number })
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-fg-muted">{t('versions.compare')}</span>
      <Select
        aria-label={t('versions.from')}
        value={left}
        onChange={(event) => setLeft(event.target.value)}
        className="w-auto min-w-28"
      >
        <option value="">{t('versions.nothing')}</option>
        {versions.map((version) => (
          <option key={version.id} value={version.id}>
            {label(version)}
          </option>
        ))}
      </Select>
      <ArrowRight aria-hidden className="size-4 text-fg-subtle" />
      <Select
        aria-label={t('versions.to')}
        value={right}
        onChange={(event) => setRight(event.target.value)}
        className="w-auto min-w-28"
      >
        <option value={DRAFT}>{t('versions.draft')}</option>
        {versions.map((version) => (
          <option key={version.id} value={version.id}>
            {label(version)}
          </option>
        ))}
      </Select>
      <Button onClick={() => onCompare(left || null, right === DRAFT ? null : right)}>
        {t('versions.compareAction')}
      </Button>
      {to ? (
        <Button variant="ghost" onClick={onClear}>
          {t('versions.back')}
        </Button>
      ) : null}
    </div>
  )
}

function Comparison({
  from,
  to,
  versions,
}: {
  from: string | null
  to: string | null
  versions: SkillVersionSummary[]
}) {
  const { t } = useTranslation('skills')
  const { skill } = useSkillScope()
  const diff = useSkillDiff(skill.id, from, to)
  const number = (id: string | null) => versions.find((item) => item.id === id)?.number
  if (diff.isPending) {
    return (
      <div aria-busy className="mt-6 grid gap-3">
        <span className="sr-only">{t('versions.comparing')}</span>
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }
  if (diff.isError)
    return <SkillLoadError skillId={skill.id} error={diff.error} onRetry={diff.refetch} />
  const changed = diff.data.files.filter((file) => file.status !== 'unchanged')
  const unchanged = diff.data.files.length - changed.length
  const added = changed.reduce((sum, file) => sum + file.added, 0)
  const removed = changed.reduce((sum, file) => sum + file.removed, 0)
  // Scripts the newer side runs: a deleted one counts among the changed files only.
  const scripts = changed.filter(runs).length
  const side = (id: string | null, fallback: string) =>
    id ? t('state.version', { number: number(id) ?? '?' }) : fallback
  return (
    <section aria-labelledby="skill-comparison" className="mt-6 grid gap-4">
      <header className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 id="skill-comparison" className="font-display text-xl font-semibold">
          {side(from, t('versions.nothing'))} → {side(to, t('versions.draft'))}
        </h2>
        <p className="text-sm text-fg-muted">
          {t('versions.summary', { count: changed.length, unchanged })}{' '}
          <span className="text-success-text">+{added}</span>{' '}
          <span className="text-danger-text">−{removed}</span>
        </p>
        {scripts ? (
          <p className="ml-auto text-sm font-semibold text-accent-text">
            {t('versions.scriptsChange', { count: scripts })}
          </p>
        ) : null}
      </header>
      {diff.data.from_name !== null && diff.data.from_name !== diff.data.to_name ? (
        <p className="text-sm text-fg-muted">
          {t('versions.renamed', { from: diff.data.from_name, to: diff.data.to_name })}
        </p>
      ) : null}
      {changed.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('versions.same')}</p>
      ) : (
        changed.map((file) => <FileDiff key={file.path} change={file} />)
      )}
    </section>
  )
}

function RollbackDialog({
  version,
  onClose,
  onSuspend,
}: {
  version: SkillVersionSummary
  onClose: () => void
  onSuspend: () => void
}) {
  const { t } = useTranslation('skills')
  const { skill, workspace, project } = useSkillScope()
  const navigate = useNavigate()
  const skillError = useSkillError()
  const rollback = useRollback(skill.id)
  const [note, setNote] = useState('')
  const admin = isAdminRole(project.role)
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="w-130">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            rollback.mutate(
              { version_id: version.id, note },
              {
                onSuccess: () => {
                  onClose()
                  navigate(skillPaths.review(workspace.slug, project.slug, skill.id))
                },
              },
            )
          }}
        >
          <DialogHeader title={t('rollback.title', { number: version.number })} />
          <DialogBody className="grid gap-4">
            <DialogDescription>{t('rollback.lead', { number: version.number })}</DialogDescription>
            <p className="text-sm text-fg-muted">{t('rollback.why')}</p>
            {admin && skill.published_number && !skill.suspended ? (
              <p className="rounded-md bg-subtle px-3 py-2 text-sm">
                {t('rollback.meanwhile', { number: skill.published_number })}{' '}
                <button
                  type="button"
                  className="font-semibold text-secondary-text underline-offset-2 hover:underline"
                  onClick={() => {
                    onClose()
                    onSuspend()
                  }}
                >
                  {t('rollback.suspendNow', { number: skill.published_number })}
                </button>
              </p>
            ) : null}
            <FormField label={t('rollback.note')} optional>
              <Textarea
                rows={2}
                value={note}
                maxLength={4000}
                onChange={(event) => setNote(event.target.value)}
              />
            </FormField>
            {skill.open_proposal ? (
              <FormAlert>{t('versions.rollbackBlocked')}</FormAlert>
            ) : rollback.error ? (
              <FormAlert>{skillError(rollback.error)}</FormAlert>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('actions.cancel')}</Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              disabled={Boolean(skill.open_proposal)}
              loading={rollback.isPending}
            >
              {t('rollback.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
