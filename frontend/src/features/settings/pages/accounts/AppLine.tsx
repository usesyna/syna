import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstanceSettings } from '@/features/admin/api'
import { useSaveLine } from '../../lines/context'
import { SwitchLine } from '../../lines/Line'
import { useChangeInstance } from '../instance'
import { Ask, LineFailed } from '../pieces'

/** Whether people reach this server from the app. Off, their devices wait: nobody is signed out. */
export function AppLine() {
  const { t } = useTranslation('settings')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.app')
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="server.app" query={settings} />
  const on = settings.data?.app_enabled
  const store = (next: boolean) =>
    void save(() => change({ app_enabled: next }), {
      undo: () => change({ app_enabled: !next }),
      keepOpen: true,
    })
  return (
    <>
      <SwitchLine
        id="server.app"
        value={on === undefined ? undefined : t(`serverAccounts.app.${on ? 'on' : 'off'}`)}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverAccounts.app.title')}
        confirmLabel={t('serverAccounts.app.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverAccounts.app.body')}</p>
      </Ask>
    </>
  )
}
