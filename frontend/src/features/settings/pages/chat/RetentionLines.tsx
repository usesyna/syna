import { useTranslation } from 'react-i18next'
import { useSetRetention, useWorkspaceRetention } from '@/features/retention/api'
import { RetentionForm } from '@/features/retention/RetentionForm'
import { periodText } from '@/features/retention/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useNow } from '@/features/sources/parts'
import { formatDateTime } from '@/lib/format'
import { useSaveLine } from '../../lines/context'
import { Line, SwitchLine } from '../../lines/Line'
import type { SettingsLineProps } from '../ChatPage'
import { LineFailed, useAccessTo } from '../pieces'
import { useChangeSettings } from './settings'

const SHOWN = 5

/** How long messages are kept in the workspace; the conversations that differ under it. */
export function RetentionLine() {
  return useAccessTo('ws.retention') === 'edit' ? <Retention /> : null
}

function Retention() {
  const { t, i18n } = useTranslation('retention')
  const workspace = useCurrentWorkspace()
  const { save, saving } = useSaveLine('ws.retention')
  const now = useNow()
  const target = { kind: 'workspace', id: workspace.id } as const
  const retention = useWorkspaceRetention(workspace.id)
  const set = useSetRetention(target)
  if (retention.isError) return <LineFailed id="ws.retention" query={retention} />
  const rule = retention.data
  const waits = rule?.starts_at && Date.parse(rule.starts_at) > now ? rule.starts_at : null
  const others = rule?.exceptions ?? []
  const names = others
    .slice(0, SHOWN)
    .map((item) => (item.name ? `#${item.name}` : t('privateChannel')))
  const why = [
    rule?.held
      ? t('heldWhy')
      : waits
        ? t('starts', { date: formatDateTime(waits, i18n.language) })
        : null,
    others.length
      ? t('exceptions', {
          count: others.length,
          names: names.join(', ') + (others.length > SHOWN ? '…' : ''),
        })
      : null,
  ].filter(Boolean)
  return (
    <Line
      id="ws.retention"
      value={
        rule &&
        (rule.days === null
          ? t('period.forever')
          : t('value', { period: periodText(t, rule.days) }))
      }
      why={why.length ? why.join(' ') : undefined}
    >
      {rule ? (
        <RetentionForm
          // A rule saved here or elsewhere starts the form again.
          key={JSON.stringify([rule.days, rule.keep_pinned, rule.keep_saved, rule.keep_used])}
          target={target}
          now={rule}
          saving={saving}
          onSave={(next, confirm) => save(() => set.mutateAsync({ rule: next, confirm }))}
        />
      ) : null}
    </Line>
  )
}

export function LegalHoldLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const { save } = useSaveLine('ws.legalHold')
  const change = useChangeSettings()
  const on = settings?.legal_hold
  return (
    <SwitchLine
      id="ws.legalHold"
      value={on === undefined ? undefined : t(`wsChat.legalHold.${on ? 'on' : 'off'}`)}
      why={t('wsChat.legalHold.why')}
      checked={Boolean(on)}
      disabled={on === undefined}
      onCheckedChange={(next) =>
        void save(() => change({ legal_hold: next }), {
          undo: () => change({ legal_hold: !next }),
          keepOpen: true,
        })
      }
    />
  )
}
