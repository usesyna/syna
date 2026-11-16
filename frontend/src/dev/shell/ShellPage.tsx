import {
  Ellipsis,
  FileText,
  House,
  Inbox,
  MessageCircle,
  Presentation,
  Share,
  Table2,
  GitFork,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Presence } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { SOURCE_STYLES } from '@/components/ui/sources'
import { AppShell } from '@/features/shell/AppShell'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { Sidebar } from '@/features/shell/Sidebar'
import type { SidebarNavItem } from '@/features/shell/Sidebar'
import { TopBar } from '@/features/shell/TopBar'
import { AskPanel } from './AskPanel'
import { AuthRedesignPage } from './AuthRedesignPage'
import {
  navTargets,
  page,
  projects,
  reviewCount,
  sources,
  user,
  workspace,
  workspaces,
} from './fixture'

const KIND_ICONS = { page: FileText, database: Table2, whiteboard: Presentation }

/** The reference screen, fed by static data, for visual comparison. */
export function ShellPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()

  const nav: SidebarNavItem[] = [
    { id: 'home', label: t('nav.home'), icon: <House aria-hidden />, href: navTargets.home },
    { id: 'ask', label: t('nav.ask'), icon: <MessageCircle aria-hidden />, href: navTargets.ask },
    {
      id: 'memories',
      label: t('nav.memories'),
      icon: <GitFork aria-hidden />,
      href: navTargets.memories,
    },
    {
      id: 'review',
      label: t('nav.review'),
      icon: <Inbox aria-hidden />,
      href: navTargets.review,
      count: reviewCount,
      countLabel: t('nav.reviewWaiting', { count: reviewCount }),
    },
  ]

  const commands: PaletteCommand[] = [
    ...nav.map((item) => ({
      id: `nav-${item.id}`,
      label: item.label,
      group: t('palette.goTo'),
      icon: item.icon,
      onSelect: () => void navigate(item.href),
    })),
    ...projects.flatMap((project) =>
      project.items.map((item) => {
        const Icon = KIND_ICONS[item.kind]
        return {
          id: `page-${item.id}`,
          label: item.title,
          group: t('palette.pages'),
          icon: <Icon aria-hidden />,
          keywords: [project.name],
          hint: project.name,
          onSelect: () => void navigate(item.href),
        }
      }),
    ),
    ...sources.map((source) => {
      const { icon: Icon, vars } = SOURCE_STYLES[source.kind]
      return {
        id: `source-${source.id}`,
        label: source.name,
        group: t('palette.sources'),
        icon: <Icon aria-hidden className={`${vars} text-(--source)`} />,
        onSelect: () => void navigate(source.href),
      }
    }),
  ]

  return (
    <AppShell
      panelLabel={t('ask.title')}
      commands={commands}
      sidebar={
        <Sidebar
          workspace={workspace}
          workspaces={workspaces}
          onWorkspaceSelect={() => {}}
          onCreateWorkspace={() => {}}
          nav={nav}
          projects={projects}
          onCreateProject={() => {}}
          sources={sources}
          onAddSource={() => {}}
          user={{ ...user, role: t('roles.admin') }}
          onOpenSettings={() => {}}
        />
      }
      topBar={
        <TopBar
          breadcrumb={[
            { label: workspace.name, href: navTargets.home },
            { label: projects[0]?.name ?? '', href: navTargets.home },
            { label: page.title },
          ]}
          level={page.level}
          presence={
            <Presence
              people={page.editors}
              label={t('presence.editing', { count: page.editors.length })}
              labelClassName="hidden min-[1240px]:inline"
            />
          }
          actions={
            <>
              <Button variant="primary" size="sm">
                <Share aria-hidden className={iconSm} />
                {t('page.share')}
              </Button>
              <IconButton label={t('page.actions')} icon={<Ellipsis aria-hidden />} />
            </>
          }
        />
      }
      panel={<AskPanel />}
    >
      <AuthRedesignPage />
    </AppShell>
  )
}
