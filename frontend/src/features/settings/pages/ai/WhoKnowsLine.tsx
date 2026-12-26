import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceRules, useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Line, SwitchLine } from '../../lines/Line'
import { useChangeSettings } from '../chat/settings'
import { Ask, LineFailed, useAccessTo } from '../pieces'

/** Whether Ask answers "who knows about ..." with people: only an owner turns it on. */
export function WhoKnowsLine() {
  const access = useAccessTo('ws.whoKnows')
  if (access === 'hidden') return null
  return access === 'edit' ? <ToChange /> : <ToRead />
}

function ToRead() {
  const { t } = useTranslation('settings')
  const rules = useWorkspaceRules(useCurrentWorkspace().id)
  if (rules.isError) return <LineFailed id="ws.whoKnows" query={rules} />
  return (
    <Line
      id="ws.whoKnows"
      value={rules.data ? t(rules.data.who_knows ? 'wsAi.who.on' : 'wsAi.who.off') : undefined}
    />
  )
}

function ToChange() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  const { save } = useSaveLine('ws.whoKnows')
  const change = useChangeSettings()
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="ws.whoKnows" query={settings} />
  const on = settings.data?.who_knows
  const owner = workspace.role === 'owner'
  return (
    <>
      <SwitchLine
        id="ws.whoKnows"
        value={on === undefined ? undefined : t(on ? 'wsAi.who.on' : 'wsAi.who.off')}
        why={on === false && !owner ? t('wsAi.who.owner') : undefined}
        checked={on ?? false}
        disabled={on === undefined || (!on && !owner)}
        // Never turned back on without the notice, so turning it off has no undo.
        onCheckedChange={(next) =>
          next ? setAsking(true) : void save(() => change({ who_knows: false }))
        }
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('wsAi.who.askTitle')}
        confirmLabel={t('wsAi.who.askConfirm')}
        onConfirm={() => {
          setAsking(false)
          void save(() => change({ who_knows: true }), {
            undo: () => change({ who_knows: false }),
          })
        }}
      >
        <div className="grid gap-2">
          <p>{t('wsAi.who.ask1')}</p>
          <p>{t('wsAi.who.ask2')}</p>
          <p>{t('wsAi.who.ask3')}</p>
        </div>
      </Ask>
    </>
  )
}
