import { ChevronRight } from 'lucide-react'
import { Suspense } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { settingsPaths } from '@/lib/paths'
import { FoundContext } from '../lines/context'
import { matches, searchWords } from '../lines/registry'
import { SettingsSheet, SheetHead } from '../lines/SettingsPage'
import { PAGES } from '../pages'
import { setSettingsQuery } from './memory'
import type { SettingsSearch } from './search'

function PlaceRow({
  to,
  icon,
  name,
  value,
}: {
  to: string
  icon: ReactNode
  name: string
  value?: ReactNode
}) {
  return (
    <Link
      to={to}
      className="grid min-h-14.5 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 border-t border-border py-2 outline-none last:border-b hover:bg-subtle focus-visible:shadow-focus min-[761px]:min-h-12 min-[761px]:grid-cols-[var(--line-name)_minmax(0,1fr)_auto]"
    >
      <span className="flex min-w-0 items-center gap-2.5">
        {icon}
        <span className="min-w-0 truncate">{name}</span>
      </span>
      <span className="col-start-1 min-w-0 truncate pl-8 text-sm text-fg-muted min-[761px]:col-start-2 min-[761px]:pl-0">
        {value}
      </span>
      <ChevronRight
        aria-hidden
        className="col-start-2 row-span-2 row-start-1 size-4 text-fg-subtle min-[761px]:col-start-3 min-[761px]:row-span-1"
      />
    </Link>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-7.5">
      <h2 className="mb-1 flex min-h-7 items-center text-md font-[650]">{title}</h2>
      <div>{children}</div>
    </section>
  )
}

/** The results of the search, in place of the page: the very lines, which change right here. */
export function SearchResults({
  search,
  workspace,
  field,
}: {
  search: SettingsSearch
  workspace: Workspace
  /** The search field itself, where the index is not beside the page. */
  field?: ReactNode
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const words = searchWords(search.query)
  const projects = (useProjects(workspace.role === 'guest' ? undefined : workspace.id).data ?? [])
    .filter((project) => matches(words, project.name))
    .slice(0, 12)
  const spaces = useWorkspaces()
    .filter((other) => other.id !== workspace.id && matches(words, label(other)))
    .slice(0, 12)
  const places = projects.length + spaces.length
  const { query, count } = search

  const title = count
    ? t('find.title', { count, query })
    : projects.length
      ? t('find.projectsFound', { count: projects.length, query })
      : spaces.length
        ? t('find.spacesFound', { count: spaces.length, query })
        : t('find.nothing', { query })
  const sentence = count ? t('find.change') : places ? t('find.openOne') : t('find.simpler')

  return (
    <SettingsSheet>
      {field}
      <div role="status">
        <SheetHead title={title} sentence={sentence} />
      </div>
      {!count && !places ? (
        <div className="flex flex-wrap gap-2">
          {(t('find.words', { returnObjects: true }) as string[]).map((word) => (
            <Button key={word} size="sm" onClick={() => setSettingsQuery(word)}>
              {word}
            </Button>
          ))}
        </div>
      ) : null}
      {[...search.found].map(([page, lines]) => {
        const Component = PAGES[page]
        return (
          <FoundContext.Provider key={page} value={lines}>
            <Suspense fallback={<Skeleton className="mt-7.5 h-12 w-full" />}>
              <Component />
            </Suspense>
          </FoundContext.Provider>
        )
      })}
      {projects.length ? (
        <Group title={t('find.projects')}>
          {projects.map((project) => (
            <PlaceRow
              key={project.id}
              to={settingsPaths.project(workspace.slug, project.slug)}
              icon={
                <Avatar
                  name={project.name}
                  icon={project.icon}
                  size="xs"
                  shape="square"
                  decorative
                />
              }
              name={project.name}
            />
          ))}
        </Group>
      ) : null}
      {spaces.length ? (
        <Group title={t('find.spaces')}>
          {spaces.map((space) => (
            <PlaceRow
              key={space.id}
              to={settingsPaths.workspace(space.slug)}
              icon={
                <Avatar name={label(space)} icon={space.icon} size="xs" shape="square" decorative />
              }
              name={label(space)}
              value={
                space.kind === 'personal'
                  ? t('menu.only')
                  : t(space.role === 'guest' ? 'menu.guest' : `menu.${space.role}Plain`)
              }
            />
          ))}
        </Group>
      ) : null}
    </SettingsSheet>
  )
}
