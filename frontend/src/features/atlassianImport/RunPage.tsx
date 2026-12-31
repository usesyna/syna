import { Check } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { isAdminRole, queryKeys, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { Spinner } from '@/components/ui/Spinner'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useAtlassianImport, useCancel, useConfirm, useReportTotals } from './api'
import type { AtlassianImport, Place } from './api'
import { Frame } from './Frame'
import { headingClasses } from './model'
import { ParityDocument } from './ParityDocument'
import { keptText, RemoveButton } from './PastImports'
import { atlassianPaths, useCameFrom } from './paths'
import { Report } from './Report'
import { Review } from './Review'
import { atlassianErrorMessage, stopReason } from './words'

/** Spaces or projects listed at once. */
const PAGE = 30

/** /w/:workspace/atlassian-import/:importId: what to choose, how far it is, or how it ended. */
export function RunPage() {
  const { t } = useTranslation('atlassianImport')
  const { importId } = useParams()
  const { role } = useCurrentWorkspace()
  const query = useAtlassianImport(importId!)
  const row = query.data
  const totals = useReportTotals(importId!, row?.state === 'done')
  // Who is no admin is told that by the frame, at once and whatever the address.
  if (isAdminRole(role) && isApiError(query.error, 404)) return <NotFoundPage />
  const whole = totals.data?.every((one) => one.state !== 'missing')
  return (
    <Frame
      title={row ? t(row.state === 'done' && whole ? 'run.whole' : `run.${row.state}`) : t('title')}
      lead={row?.state === 'analyzed' ? t('review.lead', { file: row.file_name }) : row?.file_name}
    >
      {(workspace) =>
        row ? (
          <Step row={row} workspace={workspace} />
        ) : query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : (
          <Waiting />
        )
      }
    </Frame>
  )
}

function Step({ row, workspace }: { row: AtlassianImport; workspace: Workspace }) {
  const { t, i18n } = useTranslation('atlassianImport')
  switch (row.state) {
    case 'analyzing':
      return <Reading row={row} />
    case 'analyzed':
      return row.analysis ? (
        <Review row={row} analysis={row.analysis} workspace={workspace} />
      ) : (
        <Waiting />
      )
    case 'running':
      return <Running row={row} workspace={workspace} />
    case 'done':
      return <Done row={row} workspace={workspace} />
    case 'failed':
      return <Failed row={row} workspace={workspace} />
    case 'remove_failed':
      return (
        <div className="grid gap-6">
          <FormAlert>{t('failed.removal')}</FormAlert>
          <div>
            <RemoveButton workspaceId={workspace.id} importId={row.id} />
          </div>
        </div>
      )
    case 'removing':
      return <Waiting text={t('run.removingHelp')} />
    default: {
      const kept = keptText(row.kept, i18n.language, t)
      return (
        <div className="grid justify-items-start gap-6">
          {row.state === 'removed' ? (
            <p className="max-w-(--measure) text-fg-muted">
              {kept ? t('removed.kept', { kept }) : t('removed.all')}
            </p>
          ) : null}
          <Again workspace={workspace} />
        </div>
      )
    }
  }
}

function Waiting({ text }: { text?: string }) {
  const { t } = useTranslation()
  return (
    <div aria-busy className="grid gap-4">
      <p role="status" className={text ? 'text-fg-muted' : 'sr-only'}>
        {text ?? t('ui.loading')}
      </p>
      <Skeleton className="w-2/3" />
      <Skeleton className="w-1/2" />
    </div>
  )
}

/** The backup being read: nothing is written yet, so it can be dropped. */
function Reading({ row }: { row: AtlassianImport }) {
  const { t } = useTranslation('atlassianImport')
  const cancel = useCancel(row.id)
  return (
    <div className="grid gap-6">
      {cancel.error ? <FormAlert>{atlassianErrorMessage(cancel.error)}</FormAlert> : null}
      <Waiting text={t('run.readingHelp')} />
      <div>
        <Button variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate()}>
          {t('review.cancel')}
        </Button>
      </div>
    </div>
  )
}

function Again({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  const from = useCameFrom()
  return (
    <Button asChild>
      <Link to={atlassianPaths.start(workspace.slug, from)}>{t('again')}</Link>
    </Button>
  )
}

function Running({ row, workspace }: { row: AtlassianImport; workspace: Workspace }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const { done, total } = row.progress ?? { done: 0, total: 0 }
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : 0
  const product = row.product ?? 'confluence'
  return (
    <div className="grid gap-8">
      <div className="grid gap-2">
        <div
          role="progressbar"
          aria-label={t('run.running')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
            style={{ width: `${percent}%` }}
          />
        </div>
        <p className="text-sm text-fg-muted tabular-nums">
          {!total
            ? t('run.starting')
            : done < total
              ? t(`run.count.${product}`, {
                  done: formatNumber(done, i18n.language),
                  total: formatNumber(total, i18n.language),
                })
              : // Everything is written: what is left is joining it up, and letting people in.
                t(`run.last.${product}`)}
        </p>
      </div>
      <p className="max-w-(--measure) text-fg-muted">{t(`run.leave.${product}`)}</p>
      <Brought row={row} workspace={workspace} />
      <div>
        <RemoveButton workspaceId={workspace.id} importId={row.id} />
      </div>
    </div>
  )
}

/** Each space or project chosen, with how far it is: those being written first. */
function Brought({ row, workspace }: { row: AtlassianImport; workspace: Workspace }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const [limit, setLimit] = useState(PAGE)
  const projects = useProjects(workspace.id)
  const product = row.product ?? 'confluence'
  const over = row.state === 'done'
  const all = (row.analysis?.places ?? []).filter((place) => place.target)
  const places = over ? all : [...all].sort((a, b) => order(a) - order(b))
  const finished = all.filter((place) => place.target?.state === 'done').length
  // Its project opens as each one is finished: the names here are links, and the sidebar has it.
  const queryClient = useQueryClient()
  useEffect(() => {
    if (finished) void queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) })
  }, [finished, queryClient, workspace.id])
  if (!all.length) return null
  return (
    <section aria-labelledby="brought" className="grid gap-2">
      <h2 id="brought" className={headingClasses}>
        {t(`review.places.title.${product}`)}
      </h2>
      {over ? null : (
        <p className="text-sm text-fg-muted tabular-nums">
          {t(`run.places.${product}`, { count: finished, total: all.length })}
        </p>
      )}
      <ul className="divide-y divide-border border-y border-border">
        {places.slice(0, limit).map((place) => {
          const target = place.target!
          // Opened for who may read it once everything is in it.
          const project =
            target.state === 'done'
              ? projects.data?.find((item) => item.id === target.project_id)
              : undefined
          return (
            <li
              key={place.id}
              className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 py-2.5"
            >
              <span className="min-w-0 flex-1 font-medium wrap-anywhere">
                {project ? (
                  <Link
                    to={paths.project(workspace.slug, project.slug)}
                    className="rounded-xs hover:text-secondary-text focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    {project.name}
                  </Link>
                ) : (
                  place.name || place.key
                )}
              </span>
              <span className="inline-flex items-center gap-1.5 text-sm text-fg-muted tabular-nums">
                {target.state === 'skipped' ? (
                  t('run.place.skipped')
                ) : target.state === 'done' ? (
                  <>
                    <Check aria-hidden className="size-3.5 text-success-text" />
                    {t(`review.places.elements.${product}`, {
                      count: place.elements,
                      formatted: formatNumber(place.elements, i18n.language),
                    })}
                  </>
                ) : target.state === 'running' ? (
                  <>
                    <Spinner className="size-3.5" />
                    {t('run.place.running')}
                  </>
                ) : (
                  t('run.place.waiting')
                )}
              </span>
            </li>
          )
        })}
      </ul>
      {places.length > limit ? (
        <div>
          <Button size="sm" onClick={() => setLimit(limit + PAGE)}>
            {t('review.places.more', { count: Math.min(PAGE, places.length - limit) })}
          </Button>
        </div>
      ) : null}
    </section>
  )
}

const ORDER = { running: 0, waiting: 1, done: 2, skipped: 3 }
const order = ({ target }: Place) => ORDER[target?.state ?? 'waiting']

function Done({ row, workspace }: { row: AtlassianImport; workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  return (
    <div className="grid gap-10">
      <Report row={row} slug={workspace.slug} />
      <ParityDocument row={row} />
      <Brought row={row} workspace={workspace} />
      <div className="grid gap-3 border-t border-border-strong pt-5">
        <p className="max-w-(--measure) text-sm text-fg-muted">{t('done.later')}</p>
        <div className="flex flex-wrap items-center gap-2">
          <Again workspace={workspace} />
          <RemoveButton workspaceId={workspace.id} importId={row.id} />
        </div>
      </div>
    </div>
  )
}

function Failed({ row, workspace }: { row: AtlassianImport; workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  const resume = useConfirm(row.id)
  const cancel = useCancel(row.id)
  const problem = resume.error ?? cancel.error
  return (
    <div className="grid gap-6">
      <FormAlert>
        {problem ? atlassianErrorMessage(problem) : stopReason(row.error, t, row.can_resume)}
      </FormAlert>
      {row.can_remove ? (
        <p className="max-w-(--measure) text-fg-muted">{t('failed.kept')}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {row.can_resume ? (
          <Button variant="primary" loading={resume.isPending} onClick={() => resume.mutate()}>
            {t('failed.resume')}
          </Button>
        ) : null}
        <Again workspace={workspace} />
        {row.can_remove ? (
          <RemoveButton workspaceId={workspace.id} importId={row.id} />
        ) : (
          <Button variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            {t('failed.discard')}
          </Button>
        )}
      </div>
      <Brought row={row} workspace={workspace} />
    </div>
  )
}
