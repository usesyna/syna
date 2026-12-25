import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import type { Level } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { useSearchStatus } from '@/features/search/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { useWorkspaceRules, useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line, SwitchLine } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { useChangeSettings } from '../chat/settings'
import { Ask, LineFailed, useAccessTo } from '../pieces'

/** The clearance of who sees everything: only they can take the limit away. */
const UNLIMITED = 2147483647

/** The level a limit stands for: null when everything is let through. */
export function limitLevel(levels: Level[], limit: number | null): Level | null {
  const top = levels[levels.length - 1]
  if (limit === null || !top || limit >= top.rank) return null
  return [...levels].reverse().find((level) => level.rank <= limit) ?? levels[0]!
}

export function useLimitName(levels: Level[] | undefined) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  return (level: Level | null) => {
    if (!level) return t('wsAi.limit.all')
    const name = levelName(level, tCommon)
    return t(level.id === levels?.[0]?.id ? 'wsAi.limit.only' : 'wsAi.limit.upTo', { level: name })
  }
}

export function LimitLine() {
  const access = useAccessTo('ws.aiLimit')
  if (access === 'hidden') return null
  return access === 'edit' ? <LimitToChange /> : <LimitToRead />
}

function LimitToRead() {
  const workspace = useCurrentWorkspace()
  const rules = useWorkspaceRules(workspace.id)
  const levels = useLevels(workspace.id)
  const nameOf = useLimitName(levels.data)
  if (rules.isError) return <LineFailed id="ws.aiLimit" query={rules} />
  if (levels.isError) return <LineFailed id="ws.aiLimit" query={levels} />
  return (
    <Line
      id="ws.aiLimit"
      value={
        rules.data && levels.data
          ? nameOf(limitLevel(levels.data, rules.data.external_processing_max_rank))
          : undefined
      }
    />
  )
}

function LimitToChange() {
  const { t, i18n } = useTranslation('settings')
  const label = useLineName()('ws.aiLimit')
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  const levels = useLevels(workspace.id)
  // What stays out is counted only for the limit in force.
  const out = useSearchStatus(workspace.id, false).data?.above_ceiling ?? 0
  const nameOf = useLimitName(levels.data)
  const { save, saving } = useSaveLine('ws.aiLimit')
  const change = useChangeSettings()
  const [raising, setRaising] = useState<{ limit: number | null } | null>(null)

  if (settings.isError) return <LineFailed id="ws.aiLimit" query={settings} />
  if (levels.isError) return <LineFailed id="ws.aiLimit" query={levels} />
  if (!settings.data || !levels.data) return <Line id="ws.aiLimit" value={undefined} />

  const mine = workspace.clearance_rank
  const limit = settings.data.external_processing_max_rank
  const top = levels.data[levels.data.length - 1]
  const current = limitLevel(levels.data, limit)
  const formatted = formatNumber(out, i18n.language)
  const allowed = (value: number | null) => (value === null ? mine >= UNLIMITED : value <= mine)

  function apply(next: number | null) {
    // Nobody can go back to a limit above what they see themselves.
    void save(() => change({ external_processing_max_rank: next }), {
      undo: allowed(limit) ? () => change({ external_processing_max_rank: limit }) : undefined,
    })
  }
  function choose(value: string) {
    const level = levels.data!.find((item) => item.id === value)!
    const everything = level.id === top?.id
    // Who sees up to the highest level, but not beyond, cannot take the limit away.
    const next = everything && mine >= UNLIMITED ? null : level.rank
    if (current && level.rank > current.rank) setRaising({ limit: next })
    else apply(next)
  }
  const toAll = raising && (raising.limit === null || raising.limit === top?.rank)

  return (
    <>
      <Line
        id="ws.aiLimit"
        value={
          current && out > 0
            ? t('wsAi.limit.out', { count: out, formatted, limit: nameOf(current) })
            : nameOf(current)
        }
      >
        <div className="grid gap-3">
          <Choices
            label={label}
            value={(current ?? top)?.id ?? null}
            disabled={saving}
            onChoose={choose}
            options={[...levels.data].reverse().map((level) => {
              const everything = level.id === top?.id
              const chosen = level.id === (current ?? top)?.id
              return {
                value: level.id,
                label: nameOf(everything ? null : level),
                disabled: level.rank > mine,
                hint:
                  level.rank > mine
                    ? t('wsAi.limit.beyond')
                    : everything
                      ? t('wsAi.limit.allHint')
                      : chosen && out > 0
                        ? t('wsAi.limit.outHint', { count: out, formatted })
                        : t('wsAi.limit.someOut'),
              }
            })}
          />
          <Help>{t('wsAi.limit.help')}</Help>
        </div>
      </Line>
      <Ask
        open={raising !== null}
        onOpenChange={(open) => !open && setRaising(null)}
        title={t('wsAi.limit.askTitle')}
        confirmLabel={t('wsAi.limit.askConfirm')}
        onConfirm={() => {
          if (raising) apply(raising.limit)
          setRaising(null)
        }}
      >
        <p>
          {toAll && out > 0
            ? t('wsAi.limit.askBody', { count: out, formatted })
            : t('wsAi.limit.askBodySome')}
        </p>
      </Ask>
    </>
  )
}

export function DirectMessagesLine() {
  const access = useAccessTo('ws.directMessages')
  if (access === 'hidden') return null
  return access === 'edit' ? <DirectMessagesToChange /> : <DirectMessagesToRead />
}

function useDirectMessagesName() {
  const { t } = useTranslation('settings')
  return (on: boolean) => t(on ? 'wsAi.direct.on' : 'wsAi.direct.off')
}

function DirectMessagesToRead() {
  const rules = useWorkspaceRules(useCurrentWorkspace().id)
  const nameOf = useDirectMessagesName()
  if (rules.isError) return <LineFailed id="ws.directMessages" query={rules} />
  return (
    <Line
      id="ws.directMessages"
      value={rules.data ? nameOf(rules.data.index_direct_messages) : undefined}
    />
  )
}

function DirectMessagesToChange() {
  const settings = useWorkspaceSettings(useCurrentWorkspace().id)
  const nameOf = useDirectMessagesName()
  const { save } = useSaveLine('ws.directMessages')
  const change = useChangeSettings()
  if (settings.isError) return <LineFailed id="ws.directMessages" query={settings} />
  const on = settings.data?.index_direct_messages
  return (
    <SwitchLine
      id="ws.directMessages"
      value={on === undefined ? undefined : nameOf(on)}
      checked={on ?? false}
      disabled={on === undefined}
      onCheckedChange={(next) =>
        void save(() => change({ index_direct_messages: next }), {
          undo: () => change({ index_direct_messages: !next }),
        })
      }
    />
  )
}
