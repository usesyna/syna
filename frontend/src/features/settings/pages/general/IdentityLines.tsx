import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { queryKeys } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { browserZone } from '@/features/conversations/scheduled/time'
import { timeZones } from '@/features/notifications/preferences'
import { IconPicker, SUGGESTED_ICONS } from '@/features/pages/IconPicker'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { useSaveLine } from '../../lines/context'
import { Help, SaveField } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { useChangeSettings } from '../chat/settings'
import { touch } from '../pieces'
import { useSaveWorkspace } from './save'
import { cityOf, spoken } from './zones'

export function NameLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.name')
  const workspace = useCurrentWorkspace()
  const shown = useWorkspaceLabel()(workspace)
  const { save, saving } = useSaveLine('ws.name')
  const saveWorkspace = useSaveWorkspace()
  return (
    <Line id="ws.name" value={shown}>
      <SaveField
        label={label}
        value={workspace.name}
        maxLength={200}
        autoComplete="off"
        help={t(workspace.kind === 'personal' ? 'general.nameHelpPersonal' : 'wsGeneral.name.help')}
        validate={(value) => (value ? null : t('wsGeneral.name.required'))}
        saving={saving}
        onSave={(name) =>
          void save(() => saveWorkspace({ name }), {
            undo: () => saveWorkspace({ name: workspace.name }),
          })
        }
      />
    </Line>
  )
}

export function IconLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.icon')
  const workspace = useCurrentWorkspace()
  const { save, saving } = useSaveLine('ws.icon')
  const saveWorkspace = useSaveWorkspace()
  const icon = workspace.icon ?? null
  const choose = (next: string | null) => {
    if (next === icon) return
    void save(() => saveWorkspace({ icon: next }), { undo: () => saveWorkspace({ icon }) })
  }
  return (
    <Line
      id="ws.icon"
      value={
        icon ? <span className="text-xl leading-none">{icon}</span> : t('wsGeneral.icon.initial')
      }
    >
      <div className="grid gap-3">
        <div role="group" aria-label={label} className="-ml-1.5 flex max-w-100 flex-wrap gap-1">
          {SUGGESTED_ICONS.map((emoji) => (
            <button
              key={emoji}
              type="button"
              aria-pressed={emoji === icon}
              disabled={saving}
              onClick={() => choose(emoji)}
              className={cn(
                'grid size-10 cursor-pointer place-items-center rounded-md text-xl leading-none outline-none hover:bg-subtle focus-visible:shadow-focus max-[760px]:size-11',
                emoji === icon &&
                  'bg-secondary-soft shadow-[inset_0_0_0_1px_var(--color-secondary)]',
              )}
            >
              {emoji}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <IconPicker value={icon} onChange={choose}>
            <Button className={touch}>{t('wsGeneral.icon.more')}</Button>
          </IconPicker>
          {icon ? (
            <Button
              variant="ghost"
              className={touch}
              disabled={saving}
              onClick={() => choose(null)}
            >
              {t('wsGeneral.icon.useInitial')}
            </Button>
          ) : null}
        </div>
      </div>
    </Line>
  )
}

export function TimeZoneLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.timeZone')
  const { time_zone: zone } = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const change = useChangeSettings()
  const { save, saving } = useSaveLine('ws.timeZone')
  const here = browserZone()
  const set = async (time_zone: string) => {
    await change({ time_zone })
    await queryClient.invalidateQueries({ queryKey: queryKeys.me })
  }
  const choose = (next: string) => void save(() => set(next), { undo: () => set(zone) })
  return (
    <Line id="ws.timeZone" value={cityOf(zone)}>
      <div className="grid max-w-110 justify-items-start gap-3">
        <Select
          aria-label={label}
          className="w-full max-[760px]:[&>select]:h-11"
          value={zone}
          disabled={saving}
          onChange={(event) => choose(event.target.value)}
        >
          {timeZones(zone).map((item) => (
            <option key={item} value={item}>
              {spoken(item)}
            </option>
          ))}
        </Select>
        {zone === here ? null : (
          <Button className={touch} disabled={saving} onClick={() => choose(here)}>
            {t('general.timeZoneHere', { zone: spoken(here) })}
          </Button>
        )}
        <Help>{t('wsGeneral.timeZone.help')}</Help>
      </div>
    </Line>
  )
}
