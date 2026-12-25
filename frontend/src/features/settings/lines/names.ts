import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ProjectScopeContext } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { managersOf, useWorkspaceMembers } from '../shell/frame'
import { usePageState } from './context'
import type { LineId, PageId, ServerPage, WorkspacePage, YouPage } from './registry'

/** The name of a line; `short` as it reads inside a sentence, for "Advanced". */
export function useLineName(form: 'full' | 'short' = 'full'): (id: LineId) => string {
  const { t, i18n } = useTranslation('settings')
  return (id) => {
    const full = t(`lines.${id}` as 'lines.you.name')
    if (form === 'full') return full
    const key = `short.${id}`
    if (i18n.exists(key, { ns: 'settings' })) return t(key as 'short.you.google')
    // "Bots" becomes "bots", "AI" stays.
    return /^\p{Lu}\p{Lu}/u.test(full) ? full : full.charAt(0).toLowerCase() + full.slice(1)
  }
}

export function usePageName(): (page: PageId) => string {
  const { t } = useTranslation('settings')
  return (page) => t(`pages.${page}` as 'pages.you.profile')
}

/** The address of a page, for the workspace and the project on screen. */
export function usePageHref(): (page: PageId, open?: string) => string {
  const workspace = useCurrentWorkspace()
  const project = useContext(ProjectScopeContext)
  return (page, open) => {
    const [scope, name] = page.split('.') as [string, string]
    if (scope === 'you') return settingsPaths.you(name as YouPage, open)
    if (scope === 'server') return settingsPaths.server(name as ServerPage, open)
    if (scope === 'project' && project)
      return settingsPaths.project(workspace.slug, project.slug, open)
    return settingsPaths.workspace(workspace.slug, name as WorkspacePage, open)
  }
}

export function joinNames(names: string[], language: string): string {
  return new Intl.ListFormat(language, { type: 'conjunction' }).format(names)
}

/** The first names of the people who manage a workspace, owners first; up to three. */
export function useManagers(workspace: Workspace): string[] {
  const me = useMe().data?.user.id
  const members = useWorkspaceMembers(isAdminRole(workspace.role) ? undefined : workspace).data
  return managersOf(members, me).map((member) => member.name.split(' ')[0] || member.name)
}

/** Who decides, for somebody who only reads: the tooltip of the lock. */
export function useDeciders(): string {
  const { t, i18n } = useTranslation('settings')
  const { page } = usePageState()
  const names = useManagers(useCurrentWorkspace())
  if (page.startsWith('project.') || !names.length || names.length > 3) return t('page.byManagers')
  return t('page.decide', { count: names.length, names: joinNames(names, i18n.language) })
}
