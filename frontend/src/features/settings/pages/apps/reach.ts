import { useTranslation } from 'react-i18next'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import type { Token } from '@/features/account/tokens'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { joinNames } from '../../lines/names'

interface Reach {
  /** Null for every workspace of the person, undefined for one they no longer open. */
  workspace: Workspace | null | undefined
  /** The names of the only projects, null for all of them. */
  projects: string[] | null
  /** How many the only projects are, when some of their names cannot be read. */
  projectCount?: number
  level?: string
}

/** Where an app or a key gets to, as it reads after "Reads": "in Acme, up to Internal". */
export function useWhere(): (reach: Reach) => string {
  const { t, i18n } = useTranslation('settings')
  const label = useWorkspaceLabel()
  return ({ workspace, projects, projectCount = projects?.length ?? 0, level }) => {
    const where =
      workspace === null
        ? t('youApps.reach.everywhere')
        : workspace === undefined
          ? t('youApps.reach.gone')
          : projects
            ? projects.length && projects.length === projectCount
              ? t('youApps.reach.only', { projects: joinNames(projects, i18n.language) })
              : t('youApps.reach.onlySome', { count: projectCount })
            : workspace.kind === 'personal'
              ? t('youApps.reach.personal')
              : t('youApps.reach.in', { workspace: label(workspace) })
    return level ? t('youApps.reach.upTo', { where, level }) : where
  }
}

/** What an existing key or app reaches, in one sentence. */
export function useTokenReach(token: Token): string {
  const { t } = useTranslation('settings')
  const { t: common } = useTranslation()
  const workspaces = useWorkspaces()
  const where = useWhere()
  const workspace = workspaces.find((item) => item.id === token.workspace_id)
  const projects = useProjects(token.project_ids ? workspace?.id : undefined).data
  const levels = useLevels(token.max_level_rank === null ? undefined : workspace?.id).data
  const level = levels?.find((item) => item.rank === token.max_level_rank)
  return t(token.read_only ? 'youApps.reach.read' : 'youApps.reach.write', {
    where: where({
      workspace: token.workspace_id === null ? null : workspace,
      projects: token.project_ids
        ? (projects ?? [])
            .filter((project) => token.project_ids!.includes(project.id))
            .map((project) => project.name)
        : null,
      projectCount: token.project_ids?.length,
      level: level && levelName(level, common),
    }),
  })
}
