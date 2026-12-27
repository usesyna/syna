import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstanceSettings } from '@/features/admin/api'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { SwitchLine } from '../../lines/Line'
import { useChangeInstance } from '../instance'
import { Ask, LineFailed } from '../pieces'

/** Whether the app may keep on the device what people opened. Off, their devices erase it. */
export function AppOfflineLine() {
  const { t } = useTranslation('settings')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.appOffline')
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="server.appOffline" query={settings} />
  const on = settings.data?.app_offline_enabled
  const store = (next: boolean) =>
    void save(() => change({ app_offline_enabled: next }), {
      undo: () => change({ app_offline_enabled: !next }),
      keepOpen: true,
    })
  return (
    <>
      <SwitchLine
        id="server.appOffline"
        value={on === undefined ? undefined : t(`serverAccounts.offline.${on ? 'on' : 'off'}`)}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      >
        <Help>{t('serverAccounts.offline.help')}</Help>
      </SwitchLine>
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverAccounts.offline.title')}
        confirmLabel={t('serverAccounts.offline.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverAccounts.offline.body')}</p>
      </Ask>
    </>
  )
}
