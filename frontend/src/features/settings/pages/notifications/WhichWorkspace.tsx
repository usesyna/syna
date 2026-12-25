import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { Select } from '@/components/ui/Input'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'

/** Which workspace a list is about, when the person has more than one. */
export function WhichWorkspace({
  workspaces,
  value,
  onChange,
}: {
  workspaces: Workspace[]
  value: string
  onChange: (id: string) => void
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  if (workspaces.length < 2) return null
  return (
    <Select
      aria-label={t('youNotifications.which')}
      className="w-56 max-w-full max-[760px]:[&_select]:h-11"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {workspaces.map((item) => (
        <option key={item.id} value={item.id}>
          {item.icon ? `${item.icon} ` : ''}
          {label(item)}
        </option>
      ))}
    </Select>
  )
}
