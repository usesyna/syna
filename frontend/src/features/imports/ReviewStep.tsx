import { CircleAlert, FolderInput } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelSelect } from '@/components/LevelSelect'
import { LevelTag } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Skeleton } from '@/components/ui/Skeleton'
import { usePage } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { cn } from '@/lib/cn'
import { formatDateTime, formatNumber } from '@/lib/format'
import { useCancelImport, useChangeTarget, useConfirmImport } from './api'
import type { Import } from './api'
import { Counts } from './Counts'
import { Issues } from './Issues'
import { ParentPicker } from './ParentPicker'
import { importPaths } from './paths'
import { importErrorMessage } from './codes'

interface ReviewStepProps {
  row: Import
  workspace: Workspace
  project: Project
}

/** Step two: what the archive holds, what will not come across, where it goes and who will read it. */
export function ReviewStep({ row, workspace, project }: ReviewStepProps) {
  const { t, i18n } = useTranslation('imports')
  const navigate = useNavigate()
  const personal = workspace.kind === 'personal'
  const levels = useLevels(workspace.id).data ?? []
  const parent = usePage(row.target.parent_page_id ?? undefined)
  const change = useChangeTarget(row.id)
  const confirm = useConfirmImport(row.id)
  const cancel = useCancelImport(row.id)
  const [picking, setPicking] = useState(false)

  const { analysis, target } = row
  if (!analysis) {
    return <p className="border-y border-border py-5 text-sm text-fg-muted">{t('report.hidden')}</p>
  }
  const level = levels.find((item) => item.rank === target.level_rank)
  // A page cannot be less confidential than the page it goes into.
  const minLevel = parent.data?.level_rank ?? 0
  const empty = analysis.pages === 0
  const duplicate = row.duplicates[0]
  const errors = [change.error, confirm.error, cancel.error].filter(Boolean)

  function discard() {
    cancel.mutate(undefined, {
      onSuccess: () => void navigate(importPaths.start(workspace.slug, project.slug)),
    })
  }

  return (
    <div className="grid gap-8">
      <section aria-labelledby="archive" className="grid gap-4">
        <div className="min-w-0">
          <h2 id="archive" className="truncate font-display text-xl font-semibold tracking-heading">
            {row.file_name}
          </h2>
          <p className="text-sm text-fg-subtle">{t(`format.${row.format}`)}</p>
        </div>
        <Counts
          variant="review"
          pages={analysis.pages}
          databases={analysis.databases}
          attachments={analysis.attachments}
          attachmentBytes={analysis.attachment_bytes}
        />
        {duplicate ? (
          <Callout
            tone="warning"
            label={t('review.duplicateLabel')}
            icon={<CircleAlert aria-hidden />}
          >
            {t('review.duplicate', {
              date: formatDateTime(duplicate.created_at, i18n.language),
            })}{' '}
            <Link
              to={importPaths.run(workspace.slug, project.slug, duplicate.import_id)}
              className="font-semibold text-warning-text underline underline-offset-2"
            >
              {t('review.duplicateOpen')}
            </Link>
          </Callout>
        ) : null}
        <div className="grid">
          <Issues
            tone="skip"
            title={t('issues.skipped', { count: analysis.skipped.length })}
            explanation={t('issues.skippedHelp')}
            issues={analysis.skipped}
          />
          <Issues
            tone="loss"
            title={t('issues.degraded', { count: analysis.degraded.length })}
            explanation={t('issues.degradedHelp')}
            issues={analysis.degraded}
          />
          {analysis.skipped.length + analysis.degraded.length === 0 && !empty ? (
            <p className="border-b border-border py-2.5 text-sm text-fg-muted">
              {t('issues.none')}
            </p>
          ) : null}
        </div>
      </section>

      <section aria-labelledby="destination" className="grid gap-4">
        <h2 id="destination" className="font-display text-xl font-semibold tracking-heading">
          {t('review.destination')}
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="grid gap-1.5">
            <span id="parent-label" className="text-sm font-semibold">
              {t('review.parent')}
            </span>
            <div className="flex h-(--control-md) items-center gap-2 rounded-sm border border-border-control bg-surface pr-1 pl-2.5 shadow-control">
              {target.parent_page_id && parent.isPending ? (
                <Skeleton className="w-1/2" />
              ) : parent.data ? (
                <>
                  <PageIcon
                    kind={parent.data.kind}
                    icon={parent.data.icon}
                    className="text-fg-subtle"
                  />
                  <span className="min-w-0 flex-1 truncate" aria-labelledby="parent-label">
                    {parent.data.title || t('parent.untitled')}
                  </span>
                </>
              ) : (
                <>
                  <FolderInput aria-hidden className="shrink-0 text-fg-subtle" />
                  <span className="min-w-0 flex-1 truncate">
                    {t('parent.top', { project: project.name })}
                  </span>
                </>
              )}
              <Button size="xs" variant="ghost" onClick={() => setPicking(true)}>
                {t('review.change')}
              </Button>
            </div>
          </div>
          {personal ? null : (
            <LevelSelect
              levels={levels}
              value={target.level_rank}
              onChange={(rank) => change.mutate({ level_rank: rank })}
              clearance={workspace.clearance_rank}
              min={minLevel}
              help={minLevel > 0 ? t('review.levelFloor') : undefined}
            />
          )}
        </div>

        <p
          aria-live="polite"
          aria-busy={change.isPending}
          className={cn(
            'flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-subtle px-3 py-2.5 text-sm text-fg-muted',
            'transition-opacity duration-(--duration-fast) motion-reduce:transition-none',
            change.isPending && 'opacity-60',
          )}
        >
          {personal ? (
            t('review.audiencePersonal')
          ) : (
            <>
              {level ? <LevelTag level={level} /> : null}
              <span>
                {t('review.audience', {
                  count: target.audience,
                  formatted: formatNumber(target.audience, i18n.language),
                  project: project.name,
                })}
              </span>
            </>
          )}
        </p>
      </section>

      {errors.length ? <FormAlert>{importErrorMessage(errors[0])}</FormAlert> : null}

      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
        <Button
          variant="primary"
          disabled={empty || change.isPending}
          loading={confirm.isPending}
          onClick={() => confirm.mutate()}
        >
          {t('review.start', { count: analysis.pages })}
        </Button>
        <Button variant="ghost" loading={cancel.isPending} onClick={discard}>
          {t('review.discard')}
        </Button>
        <p className="basis-full text-sm text-fg-subtle sm:ml-auto sm:basis-auto">
          {empty ? t('review.nothing') : t('review.background')}
        </p>
      </div>

      {picking ? (
        <ParentPicker
          project={project}
          value={target.parent_page_id}
          onClose={() => setPicking(false)}
          onChoose={(pageId) => {
            setPicking(false)
            change.mutate({ parent_page_id: pageId })
          }}
        />
      ) : null}
    </div>
  )
}
