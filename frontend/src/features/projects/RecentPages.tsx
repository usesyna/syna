import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Project, Workspace } from '@/api/hooks'
import { useMembers } from '@/features/people/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, timeAgo } from '@/features/pages/time'

const SHOWN = 5

/** The last pages someone changed in the past week, with who did. Nothing when none. */
export function RecentPages({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t, i18n } = useTranslation('pages')
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  // Under the key of the activity above it, which refreshes both.
  const recent = useQuery({
    queryKey: ['project-activity', project.id, 'recent'],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/activity/{kind}', {
          params: { path: { project_id: project.id, kind: 'pages' }, query: { limit: SHOWN } },
          signal,
        }),
      ),
  })
  if (!recent.data?.items.length) return null

  return (
    <ul className="border-y border-border">
      {recent.data.items.map((item) => {
        const author =
          (item.writer?.agent === 'link' ? null : item.writer?.client_name) ??
          members.data?.find((member) => member.user_id === item.updated_by_id)?.name
        return (
          <li key={item.id} className="border-b border-border last:border-b-0">
            <Link
              data-navigation-intent
              to={pagePaths.page(workspace.slug, project.slug, item.id)}
              className="flex items-center gap-3 rounded-sm px-2 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle"
            >
              <PageIcon kind={item.kind ?? 'doc'} icon={item.icon} className="text-fg-subtle" />
              <span
                className={
                  item.title ? 'min-w-0 flex-1 truncate font-medium' : 'flex-1 text-fg-subtle'
                }
              >
                {item.title || t('untitled')}
              </span>
              <span className="flex min-w-0 shrink-0 gap-x-2 text-xs whitespace-nowrap text-fg-subtle">
                {author ? <span className="max-w-40 truncate max-sm:hidden">{author}</span> : null}
                <time dateTime={item.activity_at} title={fullDate(item.activity_at, i18n.language)}>
                  {timeAgo(item.activity_at, i18n.language)}
                </time>
              </span>
            </Link>
          </li>
        )
      })}
    </ul>
  )
}
