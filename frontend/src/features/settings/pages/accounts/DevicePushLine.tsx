import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstance } from '@/api/hooks'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { SwitchLine } from '../../lines/Line'
import { useChangeInstance } from '../instance'
import { Ask, LineFailed } from '../pieces'

/** Whether this server sends notifications to browsers and to the app. */
export function DevicePushLine() {
  const { t } = useTranslation('settings')
  // Not the setting: until somebody decides, it is on where the configuration has the keys.
  const instance = useInstance()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.push')
  const [asking, setAsking] = useState(false)
  if (instance.isError) return <LineFailed id="server.push" query={instance} />
  const on = instance.data && Boolean(instance.data.push_public_key)
  const store = (next: boolean) =>
    void save(() => change({ push_enabled: next }), {
      undo: () => change({ push_enabled: !next }),
      keepOpen: true,
    })
  return (
    <>
      <SwitchLine
        id="server.push"
        value={on === undefined ? undefined : t(`serverAccounts.push.${on ? 'on' : 'off'}`)}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      >
        <Help>{t('serverAccounts.push.help')}</Help>
      </SwitchLine>
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverAccounts.push.title')}
        confirmLabel={t('serverAccounts.push.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverAccounts.push.body')}</p>
      </Ask>
    </>
  )
}
