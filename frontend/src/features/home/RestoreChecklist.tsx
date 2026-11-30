import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { isDismissed, restore } from './dismissal'

/** The workspaces whose first steps this person hid in this browser, each with a way back. */
export function RestoreChecklist() {
  const { t } = useTranslation('home')
  const me = useMe().data
  const label = useWorkspaceLabel()
  const [restored, setRestored] = useState<string[]>([])
  if (!me) return null
  const hidden = me.workspaces.filter(
    (workspace) =>
      workspace.role !== 'guest' &&
      !workspace.is_sample &&
      !restored.includes(workspace.id) &&
      isDismissed(me.user.id, workspace.id),
  )
  if (!hidden.length) return <p className="text-fg-muted">{t('checklist.noneHidden')}</p>
  return (
    <ul className="grid gap-2">
      {hidden.map((workspace) => (
        <li key={workspace.id} className="flex flex-wrap items-center justify-between gap-3">
          <span className="font-semibold">{label(workspace)}</span>
          <Button
            variant="secondary"
            onClick={() => {
              restore(me.user.id, workspace.id)
              setRestored((current) => [...current, workspace.id])
            }}
          >
            {t('checklist.restore')}
          </Button>
        </li>
      ))}
    </ul>
  )
}
