import { Check } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { EmptyState } from '@/components/ui/EmptyState'
import { Select } from '@/components/ui/Input'
import { useVerifyPage } from '@/features/pages/api'
import { VerificationMark } from '@/features/pages/VerificationMark'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { canEdit, canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { timeAgo } from '@/features/pages/time'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate, formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useMarkReviewed, useStalePages } from './api'
import type { StalePage } from './api'
import { HealthFrame } from './HealthFrame'

/** Pages to review: what nobody has edited or confirmed for a long time, most in need first. */
export function StalePagesPage() {
  const { t, i18n } = useTranslation('health')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const scope = useProjectScope()
  const [chosen, setChosen] = useState('')
  // In a project's tab the list is its own, for the people who edit it.
  const projectId = scope?.id ?? chosen
  const allowed = scope ? canEditIn(scope) : canEdit(workspace.role)
  const list = useStalePages(workspace.id, projectId, allowed)
  useScopedTitle(t('title'), t('pages.title'))

  if (!allowed) {
    return (
      <HealthFrame title={t('pages.title')}>
        <EmptyState
          titleAs="h2"
          title={t('forbidden.title')}
          description={t('forbidden.body')}
          actions={
            <Button asChild variant="primary">
              <Link
                to={
                  scope
                    ? paths.project(workspace.slug, scope.slug)
                    : paths.workspace(workspace.slug)
                }
              >
                {scope ? t('forbidden.backProject') : t('forbidden.back')}
              </Link>
            </Button>
          }
        />
      </HealthFrame>
    )
  }

  const first = list.data?.pages[0]
  const items = list.data?.pages.flatMap((page) => page.items) ?? []
  const days = first?.threshold_days
  const multipleProjects = !scope && (projects.data?.length ?? 0) > 1

  return (
    <HealthFrame title={t('pages.title')} lead={t('pages.lead')}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border pb-4">
        <p className="min-w-0 flex-1 basis-72 text-sm text-fg-muted">
          {days === undefined ? (
            <span className="text-fg-subtle">{t('pages.thresholdLoading')}</span>
          ) : (
            <>
              {t('pages.threshold', { count: days })}
              {isAdminRole(workspace.role) ? (
                <>
                  {' '}
                  <Link
                    to={paths.settings(workspace.slug, 'sharing', 'ws.stale')}
                    className="font-semibold text-secondary-text underline-offset-2 hover:underline"
                  >
                    {t('pages.change')}
                  </Link>
                </>
              ) : null}
            </>
          )}
        </p>
        {multipleProjects ? (
          <Select
            aria-label={t('pages.project')}
            value={chosen}
            onChange={(event) => setChosen(event.target.value)}
            className="w-auto min-w-44"
          >
            <option value="">{t('pages.allProjects')}</option>
            {(projects.data ?? []).map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        ) : null}
        {first ? (
          <span className="text-sm text-fg-subtle">
            {t('pages.total', {
              count: first.total,
              formatted: formatNumber(first.total, i18n.language),
            })}
          </span>
        ) : null}
      </div>

      {list.isPending ? (
        <ListLoading rows={4} className="mt-2" />
      ) : list.isError ? (
        isApiError(list.error, 403) ? (
          <p className="mt-6 text-fg-muted">{t('forbidden.body')}</p>
        ) : (
          <LoadError
            error={list.error}
            onRetry={() => void list.refetch()}
            className="p-0 pt-6 sm:p-0"
          />
        )
      ) : items.length === 0 ? (
        <EmptyState
          titleAs="h2"
          className="mt-8"
          title={t('pages.emptyTitle')}
          description={
            scope
              ? t('pages.emptyBodyProject', { count: days ?? 0, name: scope.name })
              : t('pages.emptyBody', { count: days ?? 0 })
          }
        />
      ) : (
        <>
          <ul aria-label={t('pages.title')}>
            {items.map((item) => (
              <StaleRow
                key={item.page_id}
                item={item}
                days={days ?? 0}
                projects={projects.data ?? []}
              />
            ))}
          </ul>
          {list.hasNextPage ? (
            <div className="mt-5 flex items-center gap-3">
              <Button loading={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>
                {t('pages.more')}
              </Button>
              <span className="text-sm text-fg-subtle">
                {t('pages.showing', { shown: items.length, total: first?.total ?? items.length })}
              </span>
            </div>
          ) : null}
        </>
      )}
    </HealthFrame>
  )
}

function StaleRow({
  item,
  days,
  projects,
}: {
  item: StalePage
  days: number
  projects: Project[]
}) {
  const { t, i18n } = useTranslation('health')
  const { t: tPages } = useTranslation('pages')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const levels = useLevels(workspace.kind === 'personal' ? undefined : workspace.id).data
  const review = useMarkReviewed()
  const verify = useVerifyPage()
  const expired = item.verification_state === 'expired'
  const project = projects.find((candidate) => candidate.id === item.project_id)
  const level = levels?.find((candidate) => candidate.rank === item.level_rank)
  const title = item.title || t('untitled')

  return (
    <li className="grid gap-x-6 gap-y-2 border-b border-border py-4 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0">
        <p className="flex items-center gap-2 text-md leading-snug font-semibold text-fg">
          <PageIcon kind={item.kind} icon={item.icon} className="text-fg-subtle" />
          {project ? (
            <Link
              to={pagePaths.page(workspace.slug, project.slug, item.page_id)}
              className="min-w-0 truncate rounded-xs underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {title}
            </Link>
          ) : (
            <span className="truncate">{title}</span>
          )}
        </p>
        <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
          {project ? (
            <>
              <span>{project.name}</span>
              <DotSeparator />
            </>
          ) : null}
          {level ? (
            <>
              <LevelTag level={level} plain />
              <DotSeparator />
            </>
          ) : null}
          {expired && item.verification_expires_at ? (
            <>
              <VerificationMark state="expired">
                {tPages('verification.expiredOn', {
                  date: formatDate(item.verification_expires_at, i18n.language),
                })}
              </VerificationMark>
              <DotSeparator />
            </>
          ) : null}
          <span title={formatDate(item.updated_at, i18n.language)}>
            {t('pages.edited', { time: timeAgo(item.updated_at, i18n.language) })}
          </span>
          <DotSeparator />
          <span>
            {item.reviewed_at
              ? item.reviewed_by_name
                ? t('pages.reviewedBy', {
                    date: formatDate(item.reviewed_at, i18n.language),
                    name: item.reviewed_by_name,
                  })
                : t('pages.reviewedOn', { date: formatDate(item.reviewed_at, i18n.language) })
              : t('pages.neverReviewed')}
          </span>
        </p>
        <p className="mt-1 text-xs text-fg-muted">
          {item.backlinks === 0 && item.citations === 0
            ? t('pages.unused')
            : [
                item.backlinks > 0 ? t('pages.linkedFrom', { count: item.backlinks }) : null,
                item.citations > 0 ? t('pages.citedBy', { count: item.citations }) : null,
              ]
                .filter(Boolean)
                .join(' · ')}
        </p>
      </div>
      <div className="flex items-start sm:pt-0.5">
        {expired ? (
          <Button
            size="sm"
            loading={verify.isPending}
            onClick={() =>
              verify.mutate(
                { pageId: item.page_id },
                {
                  onSuccess: () => notify({ title: tPages('verification.renewed') }),
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: tPages('verification.failed'),
                      description: errorMessage(error),
                    }),
                },
              )
            }
          >
            {tPages('verification.renew')}
          </Button>
        ) : (
          <Button
            size="sm"
            loading={review.isPending}
            onClick={() =>
              review.mutate(item.page_id, {
                onSuccess: () =>
                  notify({
                    title: t('pages.reviewed', { title }),
                    description: t('pages.reviewedAgain', { count: days }),
                  }),
                onError: (error) =>
                  notify({
                    tone: 'error',
                    title: t('pages.reviewFailed'),
                    description: errorMessage(error),
                  }),
              })
            }
          >
            <Check aria-hidden />
            {t('pages.stillAccurate')}
          </Button>
        )}
      </div>
    </li>
  )
}
