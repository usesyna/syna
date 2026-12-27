import { FoldHorizontal, Plus, UnfoldHorizontal } from 'lucide-react'
import { useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole, useDefaultProject, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { useHasPages } from '@/features/pages/ProjectPages'
import {
  ShellPageContext,
  TopBarSlot,
  useCurrentWorkspace,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { useLayout } from '@/lib/layout'
import { useConnections } from '@/features/sources/api'
import { SortNotice } from '@/features/sources/SortNotice'
import { audienceOf } from './checklist'
import { useChecklistDismissed } from './dismissal'
import { FirstRun } from './FirstRun'
import { partOfDay } from './greeting'
import { HomeFeed } from './HomeFeed'
import { WorkspaceMark } from './WorkspaceMark'
import { SampleBanner } from './SampleBanner'
import { SetupChecklist } from './SetupChecklist'
import { useHomeWide } from './width'

/** The ways to begin, while a workspace without sources has no page either. */
function Fresh({ workspace, guided }: { workspace: Workspace; guided: boolean }) {
  const { t } = useTranslation('home')
  const project = useDefaultProject(workspace.id)
  if (useHasPages(workspace.id) !== false) return null
  return (
    <>
      <p className="max-w-(--measure) text-fg-muted">
        {t(workspace.kind === 'personal' ? 'firstRun.introPersonal' : 'firstRun.introCompany')}{' '}
        {t('firstRun.ask')}
      </p>
      <FirstRun
        workspace={workspace}
        project={project}
        canWrite={isAdminRole(workspace.role) || workspace.role === 'editor'}
        sampleOnly={guided}
      />
    </>
  )
}

function WorkspaceSetup({ workspace, userId }: { workspace: Workspace; userId: string }) {
  const connections = useConnections(workspace.id)
  const [dismissed] = useChecklistDismissed(userId, workspace.id)
  // The first steps lead the way: the ways to begin then only add the sample company.
  // Hidden, they leave the ways to begin whole again.
  const guided = Boolean(audienceOf(workspace.role)) && !workspace.is_sample && !dismissed
  return (
    <>
      {workspace.is_sample && <SampleBanner workspace={workspace} />}
      {connections.isSuccess && connections.data.length === 0 && (
        <Fresh workspace={workspace} guided={guided} />
      )}
      {audienceOf(workspace.role) && !workspace.is_sample && (
        <SetupChecklist workspace={workspace} />
      )}
    </>
  )
}

export function HomePage() {
  const workspace = useCurrentWorkspace()
  const all = useContext(ShellPageContext)?.allWorkspaces
  return <Home key={all ? 'all' : workspace.id} />
}

function Home() {
  const { t, i18n } = useTranslation('home')
  const { t: tPages } = useTranslation('pages')
  const workspace = useCurrentWorkspace()
  const shell = useContext(ShellPageContext)
  const me = useMe().data
  const label = useWorkspaceLabel()
  const [filter, setFilter] = useState<string | null>(null)
  const spaces = me?.workspaces ?? []
  const all = shell?.allWorkspaces
  const selected = all ? spaces.find((w) => w.id === filter) : workspace
  const setup = selected ?? workspace
  const [more, setMore] = useState(false)
  const layout = useLayout()
  const [wide, setWide] = useHomeWide(
    me?.user.id ?? '',
    all ? 'all' : workspace.id,
    workspace.page_display.full_width,
  )
  usePageTitle(t('title'))
  if (!me) return null
  const chips = more ? spaces : spaces.slice(0, 5)
  if (all && selected && !chips.includes(selected)) chips.push(selected)
  return (
    <Page
      className={cn('sm:px-12', wide ? 'max-w-none' : 'max-w-190')}
      title={t(`welcome.${partOfDay(new Date())}`, { name: me.user.name.split(/\s+/)[0] })}
      eyebrow={new Intl.DateTimeFormat(i18n.language, {
        weekday: 'long',
        month: 'long',
        day: 'numeric',
      }).format(new Date())}
      below={
        <div
          role="group"
          aria-label={t('feed.filter')}
          className="flex flex-wrap items-center gap-1.5"
        >
          {all ? (
            <>
              <Button
                size="xs"
                aria-pressed={!selected}
                variant={selected ? 'secondary' : 'ghost'}
                onClick={() => setFilter(null)}
              >
                {t('feed.all')}
              </Button>
              {chips.map((w) => (
                <Button
                  key={w.id}
                  variant={selected?.id === w.id ? 'ghost' : 'secondary'}
                  size="xs"
                  aria-pressed={selected?.id === w.id}
                  onClick={() => setFilter(w.id)}
                >
                  <WorkspaceMark workspace={w} />
                  {label(w)}
                </Button>
              ))}
              {(more || chips.length < spaces.length) && (
                <Button
                  size="xs"
                  variant="ghost"
                  aria-expanded={more}
                  onClick={() => setMore(!more)}
                >
                  {more
                    ? t('feed.less')
                    : t('feed.moreSpaces', { count: spaces.length - chips.length })}
                </Button>
              )}
            </>
          ) : (
            <>
              <span className="flex items-center gap-1 rounded-sm bg-secondary-soft px-2 py-1 text-xs font-semibold text-secondary-text">
                <WorkspaceMark workspace={workspace} />
                {t('feed.only', { workspace: label(workspace) })}
              </span>
              <Button size="xs" variant="ghost" onClick={shell?.showAllWorkspaces}>
                {t('feed.showAll')}
              </Button>
            </>
          )}
        </div>
      }
    >
      {layout !== 'full' ? null : (
        <TopBarSlot slot="actions">
          <SegmentedControl
            label={tPages('display.full_width.label')}
            value={wide ? 'wide' : 'narrow'}
            onValueChange={(value) => setWide(value === 'wide')}
            options={[
              {
                value: 'narrow',
                label: tPages('display.full_width.false'),
                icon: <FoldHorizontal aria-hidden className="size-3.5" />,
              },
              {
                value: 'wide',
                label: tPages('display.full_width.true'),
                icon: <UnfoldHorizontal aria-hidden className="size-3.5" />,
              },
            ]}
          />
        </TopBarSlot>
      )}
      {shell?.firstCreateKind && (
        <TopBarSlot slot="actions">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => shell.requestCreate?.(shell.firstCreateKind!)}
          >
            <Plus aria-hidden />
            {t('feed.new')}
          </Button>
        </TopBarSlot>
      )}
      <div className="grid gap-7">
        {setup.role !== 'guest' && (
          <WorkspaceSetup key={setup.id} workspace={setup} userId={me.user.id} />
        )}
        <SortNotice workspaceId={selected?.id} />
        <HomeFeed
          key={[me.user.id, selected?.id ?? 'all'].join('/')}
          spaces={spaces}
          workspaceId={selected?.id}
          userId={me.user.id}
        />
      </div>
    </Page>
  )
}
