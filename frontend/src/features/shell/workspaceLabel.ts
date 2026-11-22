import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'

/**
 * How a workspace is named in the interface. A personal workspace is created
 * with the name of its owner; while it keeps that name it is shown as "Personal".
 */
export function useWorkspaceLabel(): (workspace: Workspace) => string {
  const { t } = useTranslation('shell')
  const userName = useMe().data?.user.name
  return useCallback(
    (workspace) =>
      workspace.kind === 'personal' && workspace.name === userName ? t('personal') : workspace.name,
    [t, userName],
  )
}
