import { useTranslation } from 'react-i18next'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { shapeOf, tokenSentence } from './tokenSentence'
import type { Token } from './tokens'

/** What a token reaches, in one sentence. Names fill in as the workspace's data arrives. */
export function TokenReach({ token }: { token: Token }) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  const workspace = workspaces.find((item) => item.id === token.workspace_id)
  const projects = useProjects(token.project_ids ? workspace?.id : undefined)
  const levels = useLevels(token.max_level_rank !== null ? workspace?.id : undefined)
  const level = levels.data?.find((item) => item.rank === token.max_level_rank)

  const shape = shapeOf(
    token,
    {
      workspaceName: workspace ? label(workspace) : undefined,
      projects: projects.data,
      levelName: level ? levelName(level, tCommon) : undefined,
    },
    t('tokens.unknownWorkspace'),
  )
  return <>{tokenSentence(shape, t, i18n.language)}</>
}
