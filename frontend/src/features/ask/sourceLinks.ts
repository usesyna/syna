import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspaces } from '@/api/hooks'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatDate } from '@/lib/format'
import { mirrorPath } from '@/lib/mirrors'
import { paths } from '@/lib/paths'
import { serverOrigin } from '@/lib/server'
import type { AskSource } from './api'
import { ScopePlacesContext } from './scope'
import type { ScopePlaces } from './scope'

/** The source type of what a person asked Syna to remember about themselves. */
const PERSONAL_MEMORY = 'personal'

/**
 * Where a source opens: a page or whiteboard of this workspace opens as itself, any other
 * item of this workspace in the memory panel, and an item of another workspace
 * on its own page there.
 */
export type SourceTarget =
  { kind: 'link'; href: string } | { kind: 'panel'; itemId: string } | { kind: 'none' }

/**
 * The date to show with a source: when it was written or last changed where it comes from.
 * When that is not known, when it was added to Syna, said as such. When the source changed after
 * the answer, that too: the words and the date shown are those the answer used.
 */
export function useSourceDate() {
  const { t, i18n } = useTranslation('ask')
  return (source: Pick<AskSource, 'dated_at' | 'occurred_at' | 'changed_since'>): string | null => {
    const date = source.dated_at
      ? formatDate(source.dated_at, i18n.language)
      : source.occurred_at
        ? t('sources.added', { date: formatDate(source.occurred_at, i18n.language) })
        : null
    const changed = source.changed_since ? t('sources.changed') : null
    return [date, changed].filter(Boolean).join(', ') || null
  }
}

/** `places` stands in for the screen's own, where the hook runs above their provider. */
export function useSourceTargets(places?: ScopePlaces) {
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  // The projects of every workspace the person reads, as the Ask screen reads them once for
  // all its rows.
  const projects = (useContext(ScopePlacesContext) ?? places)?.projects

  const target = (source: AskSource): SourceTarget => {
    if (source.state !== 'available') return { kind: 'none' }
    if (!source.item_id) {
      // Agent mode: what a tool read without a memory item, a page, a whiteboard or a
      // conversation; the short links find its workspace and project.
      if (source.page_id) return { kind: 'link', href: `/pages/${source.page_id}` }
      if (source.whiteboard_id) {
        return { kind: 'link', href: `/whiteboards/${source.whiteboard_id}` }
      }
      if (source.conversation_id) {
        const home = workspaces.find((item) => item.id === source.workspace_id) ?? workspace
        return { kind: 'link', href: paths.conversation(home.slug, source.conversation_id) }
      }
      return { kind: 'none' }
    }
    if (source.workspace_id && source.workspace_id !== workspace.id) {
      const other = workspaces.find((item) => item.id === source.workspace_id)
      return other
        ? { kind: 'link', href: paths.memory(other.slug, source.item_id) }
        : { kind: 'none' }
    }
    const project = projects?.find((item) => item.id === source.project_id)
    const mirror = project ? mirrorPath(workspace.slug, project.slug, source) : null
    if (mirror) return { kind: 'link', href: mirror }
    return { kind: 'panel', itemId: source.item_id }
  }

  /** Where it lives: its project here, or the other workspace it belongs to and its project. */
  const place = (source: AskSource): string | null => {
    if (source.workspace_id && source.workspace_id !== workspace.id) {
      const other = workspaces.find((item) => item.id === source.workspace_id)
      const project = projects?.find((item) => item.id === source.project_id)
      return other ? [label(other), project?.name].filter(Boolean).join(' / ') : null
    }
    return projects?.find((item) => item.id === source.project_id)?.name ?? null
  }

  /** A link to paste elsewhere: the original in its source, or the item in Syna. */
  const shareLink = (source: AskSource): string | null => {
    if (source.url) return source.url
    const found = target(source)
    if (found.kind === 'link') return `${serverOrigin}${found.href}`
    if (found.kind === 'panel') {
      return `${serverOrigin}${paths.memory(workspace.slug, found.itemId)}`
    }
    return null
  }

  // Shown without a level: a source of a personal workspace, or the person's own memory, which
  // takes the lowest level yet is read by them alone.
  const isPersonal = (source: AskSource) =>
    source.source_type === PERSONAL_MEMORY ||
    workspaces.find((item) => item.id === source.workspace_id)?.kind === 'personal'

  return { target, place, shareLink, isPersonal }
}
