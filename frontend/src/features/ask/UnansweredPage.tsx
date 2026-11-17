import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Check,
  CheckCheck,
  FilePlus,
  FileText,
  HeartPulse,
  RotateCcw,
  ShieldCheck,
  X,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { EmptyState } from '@/components/ui/EmptyState'
import { Input, Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { iconSm } from '@/components/ui/icon'
import { HealthFrame } from '@/features/health/HealthFrame'
import { invalidatePages, pageKeys, usePage } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { canEdit } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { usePageSuggestions, useReviewUnanswered, useUnanswered } from './api'
import type { Unanswered, UnansweredStatus } from './api'

/** Knowledge health: what Ask Syna could not answer, for the people who can fix it. */
export function UnansweredPage() {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const [status, setStatus] = useState<UnansweredStatus>('open')
  const scope = useProjectScope()
  const [chosen, setChosen] = useState('')
  // In a project's tab the questions are its own.
  const projectId = scope?.id ?? chosen
  useScopedTitle(t('health.title'))

  const isAdmin = isAdminRole(workspace.role)
  const editable = (projects.data ?? []).filter((project) => canEdit(project.role))
  const allowed = isAdmin || (scope ? canEdit(scope.role) : editable.length > 0)
  const list = useUnanswered(
    workspace.id,
    { status, projectId: projectId || undefined },
    projects.isSuccess && allowed,
  )

  if (projects.isSuccess && !allowed) {
    return (
      <HealthFrame title={t('health.title')}>
        <EmptyState
          icon={ShieldCheck}
          titleAs="h2"
          title={t('health.forbiddenTitle')}
          description={t('health.forbiddenBody')}
          actions={
            <Button asChild variant="primary">
              <Link
                to={scope ? paths.project(workspace.slug, scope.slug) : paths.ask(workspace.slug)}
              >
                {scope ? t('health.backToProject') : t('health.backToAsk')}
              </Link>
            </Button>
          }
        />
      </HealthFrame>
    )
  }

  const filterProjects = scope ? [] : isAdmin ? (projects.data ?? []) : editable

  return (
    <HealthFrame title={t('health.title')} lead={t('health.lead')}>
      <p className="-mt-2 mb-6 flex items-start gap-2 text-sm text-fg-subtle">
        <ShieldCheck aria-hidden className={`${iconSm} mt-0.5 shrink-0`} />
        {t('health.anonymous')}
      </p>
      <div className="flex flex-wrap items-center gap-3 border-b border-border pb-4">
        <SegmentedControl
          label={t('health.status')}
          value={status}
          onValueChange={setStatus}
          options={[
            { value: 'open', label: t('health.open') },
            { value: 'addressed', label: t('health.addressed') },
            { value: 'dismissed', label: t('health.dismissed') },
          ]}
        />
        {filterProjects.length > 1 ? (
          <Select
            aria-label={t('health.project')}
            value={chosen}
            onChange={(event) => setChosen(event.target.value)}
            className="w-auto min-w-44"
          >
            <option value="">{isAdmin ? t('health.allProjects') : t('health.myProjects')}</option>
            {filterProjects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        ) : null}
        {list.data ? (
          <span className="ml-auto text-sm text-fg-subtle">
            {t('health.total', { count: list.data.total })}
          </span>
        ) : null}
      </div>

      {list.isPending || projects.isPending ? (
        <ListLoading className="mt-4" />
      ) : list.isError ? (
        isApiError(list.error, 403) ? (
          <p className="mt-6 text-fg-muted">{t('health.forbiddenBody')}</p>
        ) : (
          <LoadError error={list.error} onRetry={() => void list.refetch()} />
        )
      ) : list.data.items.length ? (
        <ul aria-label={t('health.title')}>
          {list.data.items.map((entry) => (
            <Entry key={entry.id} entry={entry} projects={projects.data ?? []} />
          ))}
        </ul>
      ) : (
        <EmptyState
          icon={HeartPulse}
          titleAs="h2"
          className="mt-8"
          title={status === 'open' ? t('health.emptyTitle') : t('health.emptyOther')}
          description={
            status !== 'open'
              ? t('health.emptyOtherBody')
              : scope
                ? t('health.emptyBodyProject', { name: scope.name })
                : t('health.emptyBody')
          }
        />
      )}
    </HealthFrame>
  )
}

function Entry({ entry, projects }: { entry: Unanswered; projects: Project[] }) {
  const { t, i18n } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const review = useReviewUnanswered(workspace.id)
  const project =
    projects.find((item) => item.id === entry.project_id) ??
    (entry.project_id ? undefined : projects.find((item) => item.is_default))
  const canWrite = project ? canEdit(project.role) : false

  const act = (status: UnansweredStatus, pageId?: string | null) =>
    review.mutate(
      { id: entry.id, status, pageId },
      {
        onSuccess: () =>
          notify({
            title:
              status === 'open'
                ? t('health.reopened')
                : status === 'dismissed'
                  ? t('health.wasDismissed')
                  : t('health.wasAddressed'),
            action:
              status === 'open'
                ? undefined
                : {
                    label: t('list.undo'),
                    onClick: () => review.mutate({ id: entry.id, status: entry.status }),
                  },
          }),
        onError: (error) =>
          notify({ tone: 'error', title: t('health.failed'), description: errorMessage(error) }),
      },
    )

  const write = useMutation({
    mutationFn: (target: Project) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/pages', {
          params: { path: { project_id: target.id } },
          body: { title: entry.question.slice(0, 200), kind: 'doc' },
        }),
      ),
    onSuccess: (page, target) => {
      queryClient.setQueryData(pageKeys.page(page.id), page)
      void invalidatePages(queryClient)
      void navigate(pagePaths.page(workspace.slug, target.slug, page.id), {
        state: { created: true },
      })
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('health.writeFailed'), description: errorMessage(error) }),
  })

  return (
    <li className="border-b border-border py-5">
      <p className="text-md leading-snug font-semibold text-fg">{entry.question}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
        <Badge tone={entry.kind === 'answered_badly' ? 'warning' : undefined}>
          {entry.kind === 'answered_badly' ? t('health.answeredBadly') : t('health.notCovered')}
        </Badge>
        <span>{t('health.times', { count: entry.count })}</span>
        <DotSeparator />
        <span>
          {t('health.last', { time: formatRelative(entry.last_asked_at, i18n.language) })}
        </span>
        <DotSeparator />
        <span>
          {entry.project_id ? (project?.name ?? t('health.aProject')) : t('health.wholeWorkspace')}
        </span>
      </div>
      {entry.last_reason ? (
        <p className="mt-2 border-l-2 border-border-strong pl-2.5 text-sm text-fg-muted">
          {entry.last_reason}
        </p>
      ) : null}
      {entry.page_id ? <AnsweredBy pageId={entry.page_id} projects={projects} /> : null}

      <div className="mt-3 flex flex-wrap gap-2">
        {entry.status === 'open' ? (
          <>
            {canWrite && project ? (
              <Button size="sm" loading={write.isPending} onClick={() => write.mutate(project)}>
                <FilePlus aria-hidden />
                {t('health.write')}
              </Button>
            ) : null}
            <AddressedPicker onPick={(pageId) => act('addressed', pageId)} />
            <Button size="sm" variant="ghost" onClick={() => act('dismissed')}>
              <X aria-hidden />
              {t('health.dismiss')}
            </Button>
          </>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => act('open')}>
            <RotateCcw aria-hidden />
            {t('health.reopen')}
          </Button>
        )}
      </div>
    </li>
  )
}

function AnsweredBy({ pageId, projects }: { pageId: string; projects: Project[] }) {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const page = usePage(pageId).data
  const project = projects.find((item) => item.id === page?.project_id)
  if (!page || !project) return null
  return (
    <p className="mt-2 flex items-center gap-1.5 text-sm text-fg-muted">
      <FileText aria-hidden className={iconSm} />
      {t('health.answeredBy')}{' '}
      <Link
        to={pagePaths.page(workspace.slug, project.slug, page.id)}
        className="font-semibold text-secondary-text underline-offset-2 hover:underline"
      >
        {page.title || t('sources.untitled')}
      </Link>
    </p>
  )
}

/** Marks a question as addressed, optionally naming the page that now answers it. */
function AddressedPicker({ onPick }: { onPick: (pageId: string | null) => void }) {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const found = usePageSuggestions(workspace.id, text)
  const pages = text.trim() ? (found.data?.items ?? []) : []
  const pick = (pageId: string | null) => {
    setOpen(false)
    setText('')
    onPick(pageId)
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="sm">
          <CheckCheck aria-hidden />
          {t('health.markAddressed')}
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-90 p-0">
        <div className="p-3 pb-2">
          <label htmlFor="addressed-page" className="text-sm font-semibold text-fg">
            {t('health.whichPage')}
          </label>
          <Input
            id="addressed-page"
            autoFocus
            className="mt-1.5"
            value={text}
            placeholder={t('health.pagePlaceholder')}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
        {pages.length ? (
          <ul className="max-h-56 overflow-y-auto border-t border-border p-1">
            {pages.map((page) => (
              <li key={page.item_id}>
                <button
                  type="button"
                  disabled={!page.page_id}
                  onClick={() => pick(page.page_id)}
                  className="flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-xs px-2 text-left text-sm font-medium hover:bg-muted focus-visible:bg-muted focus-visible:outline-none"
                >
                  <FileText aria-hidden className={`${iconSm} text-fg-subtle`} />
                  <span className="truncate">{page.title}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : text.trim() && !found.isFetching ? (
          <p className="border-t border-border px-3 py-2.5 text-sm text-fg-subtle">
            {t('health.noPage')}
          </p>
        ) : null}
        <div className="flex justify-end border-t border-border bg-subtle px-3 py-2">
          <Button size="sm" variant="ghost" onClick={() => pick(null)}>
            <Check aria-hidden />
            {t('health.withoutPage')}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
