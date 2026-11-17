import { ListChecks, Plus, Workflow } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import type { SidebarNavItem } from '@/features/shell/Sidebar'
import { openLivingBlockDialog } from './living/events'
import { ruleScopes } from './parts'
import { automationPaths } from './paths'

const PAGE_PATH = /\/w\/[^/]+\/p\/[^/]+\/pages\/[^/]+$/

/**
 * What the shell shows of the automations: an entry in the sidebar for the
 * people who write rules, and palette commands to open them, create one, or add
 * a living block to the page that is open.
 */
export function useAutomationShell(workspace: Workspace | undefined, pathname: string) {
  const { t } = useTranslation('automations')
  const navigate = useNavigate()
  const projects = useProjects(workspace?.id).data ?? []
  if (!workspace) return { navItem: null, commands: [] as PaletteCommand[] }
  const writer = ruleScopes(workspace, projects).length > 0
  const navItem: Omit<SidebarNavItem, 'current'> | null = writer
    ? {
        id: 'automations',
        label: t('nav'),
        icon: <Workflow aria-hidden />,
        href: automationPaths.home(workspace.slug),
      }
    : null
  const group = t('palette.group')
  const commands: PaletteCommand[] = writer
    ? [
        {
          id: 'automation-new',
          label: t('palette.newRule'),
          group,
          icon: <Plus aria-hidden />,
          keywords: ['rule', 'automation', 'regola', 'automazione'],
          href: automationPaths.create(workspace.slug),
          onSelect: () => void navigate(automationPaths.create(workspace.slug)),
        },
        ...(PAGE_PATH.test(pathname)
          ? [
              {
                id: 'automation-living-block',
                label: t('palette.livingBlock'),
                group,
                icon: <ListChecks aria-hidden />,
                keywords: ['living', 'block', 'blocco', 'vivo', 'automatic'],
                onSelect: () => openLivingBlockDialog(),
              },
            ]
          : []),
      ]
    : []
  return { navItem, commands }
}
