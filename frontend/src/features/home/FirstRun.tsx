import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useCreateSample, useRemoveSample, useSampleStatus } from './api'

interface FirstRunProps {
  workspace: Workspace
  project: Project | undefined
  /** Whether this person may add pages and sources here. */
  canWrite: boolean
  /** The first steps below offer the source and the page: only the sample company is left. */
  sampleOnly?: boolean
}

/** Three quiet ways to begin, for a workspace that has no pages and no sources yet. */
export function FirstRun({ workspace, project, canWrite, sampleOnly = false }: FirstRunProps) {
  const { t } = useTranslation('home')
  if (!canWrite) {
    return <p className="max-w-(--measure) text-fg-muted">{t('firstRun.waiting')}</p>
  }
  if (sampleOnly) return <SampleCard />
  return (
    <section aria-labelledby="first-run-title">
      <h2 id="first-run-title" className="font-display text-xl font-semibold tracking-heading">
        {t('firstRun.title')}
      </h2>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <SampleCard />
        <PathCard
          title={t('firstRun.source.title')}
          body={t('firstRun.source.body')}
          action={
            <Button asChild>
              <Link to={paths.sources(workspace.slug)}>{t('firstRun.source.action')}</Link>
            </Button>
          }
        />
        <PathCard
          title={t('firstRun.page.title')}
          body={
            workspace.kind === 'personal'
              ? t('firstRun.page.bodyPersonal')
              : t('firstRun.page.body')
          }
          action={
            project ? (
              <Button asChild>
                <Link to={paths.project(workspace.slug, project.slug)}>
                  {t('firstRun.page.action', { project: project.name })}
                </Link>
              </Button>
            ) : (
              <Skeleton className="h-(--control-md) w-28" />
            )
          }
        />
      </div>
    </section>
  )
}

function PathCard({
  title,
  body,
  action,
  children,
  emphasis = false,
}: {
  title: string
  body: string
  action?: ReactNode
  children?: ReactNode
  emphasis?: boolean
}) {
  return (
    <div
      className={cn(
        'flex flex-col gap-2 rounded-lg border p-4',
        emphasis ? 'border-secondary-text/30 bg-secondary-soft' : 'border-border',
      )}
    >
      <h3 className="font-semibold">{title}</h3>
      <p className="flex-1 text-sm leading-normal text-fg-muted">{body}</p>
      {children}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  )
}

/** Loads the sample company, shows how far it is, and lands in it once it is ready. */
function SampleCard() {
  const { t } = useTranslation('home')
  const status = useSampleStatus()
  const create = useCreateSample()
  const remove = useRemoveSample()
  const workspaces = useWorkspaces()
  const navigate = useNavigate()
  // Only a sample this person just asked for takes them in on its own.
  const [armed, setArmed] = useState(false)

  const sample = status.data?.sample ?? null
  const sampleWorkspace = workspaces.find((item) => item.id === sample?.workspace_id)
  const ready = sample?.state === 'ready'
  useEffect(() => {
    if (armed && ready && sampleWorkspace) void navigate(paths.workspace(sampleWorkspace.slug))
  }, [armed, ready, sampleWorkspace, navigate])

  if (status.isPending) {
    return <Skeleton className="h-40 w-full rounded-lg" />
  }
  if (!sample && !status.data?.offered) return null

  const start = () => {
    setArmed(true)
    create.mutate()
  }
  const startAgain = () => {
    if (!sample) return
    remove.mutate(sample.workspace_id, { onSuccess: start })
  }
  const failure = create.error ?? remove.error ?? (status.isError ? status.error : null)

  return (
    <PathCard
      emphasis
      title={t('firstRun.sample.title')}
      body={
        sample?.state === 'failed'
          ? t('firstRun.sample.failed')
          : ready
            ? t('firstRun.sample.ready')
            : t('firstRun.sample.body')
      }
      action={
        !sample ? (
          <Button variant="primary" loading={create.isPending} onClick={start}>
            {t('firstRun.sample.action')}
          </Button>
        ) : ready ? (
          sampleWorkspace ? (
            <Button variant="primary" asChild>
              <Link to={paths.workspace(sampleWorkspace.slug)}>{t('firstRun.sample.open')}</Link>
            </Button>
          ) : null
        ) : sample.state === 'failed' ? (
          <Button
            variant="primary"
            loading={remove.isPending || create.isPending}
            onClick={startAgain}
          >
            {t('firstRun.sample.retry')}
          </Button>
        ) : null
      }
    >
      {sample?.state === 'creating' ? (
        <div className="grid gap-1.5" role="status">
          <div
            role="progressbar"
            aria-label={t('firstRun.sample.loading')}
            aria-valuemin={0}
            aria-valuemax={sample.steps_total}
            aria-valuenow={sample.steps_done}
            className="h-1.5 overflow-hidden rounded-full bg-secondary-text/15"
          >
            <div
              className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out"
              style={{
                width: `${Math.max(6, (sample.steps_done / Math.max(1, sample.steps_total)) * 100)}%`,
              }}
            />
          </div>
          <p className="text-xs text-fg-muted tabular-nums">
            {t('firstRun.sample.loading')}{' '}
            {t('firstRun.sample.progress', { done: sample.steps_done, total: sample.steps_total })}
          </p>
        </div>
      ) : null}
      {failure ? (
        <FormAlert>{`${t('firstRun.sample.error')}. ${errorMessage(failure)}`}</FormAlert>
      ) : null}
    </PathCard>
  )
}
