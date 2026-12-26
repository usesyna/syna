import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstanceSettings } from '@/features/admin/api'
import { useSaveLine } from '../lines/context'
import { Choices } from '../lines/controls'
import { Advanced, Line, Section, SwitchLine } from '../lines/Line'
import { useLineName } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import { ServerGuideLine } from './agents/ServerGuideLine'
import { ReportsLine } from './agents/ReportsLine'
import { useChangeInstance } from './instance'
import { Ask, LineFailed } from './pieces'

export default function ServerAgentsPage() {
  return (
    <SettingsPage page="server.agents">
      <Section>
        <AskLine />
        <AgentsSwitchLine />
        <ServerGuideLine />
        <ReportsLine />
      </Section>
      <Advanced>
        <ConnectionLine />
      </Advanced>
    </SettingsPage>
  )
}

function AskLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('server.ask')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save, saving } = useSaveLine('server.ask')
  if (settings.isError) return <LineFailed id="server.ask" query={settings} />
  const mode = settings.data && (settings.data.ask_agent_mode ? 'proposes' : 'answers')
  return (
    <Line id="server.ask" value={mode && t(`serverAgents.ask.${mode}`)}>
      {mode ? (
        <Choices<'proposes' | 'answers'>
          label={label}
          value={mode}
          disabled={saving}
          onChoose={(next) =>
            void save(() => change({ ask_agent_mode: next === 'proposes' }), {
              undo: () => change({ ask_agent_mode: next !== 'proposes' }),
            })
          }
          options={(['proposes', 'answers'] as const).map((value) => ({
            value,
            label: t(`serverAgents.ask.${value}`),
            hint: t(`serverAgents.ask.${value}Hint`),
          }))}
        />
      ) : null}
    </Line>
  )
}

/** Stops every agent of every workspace, or lets them work again. */
function AgentsSwitchLine() {
  const { t } = useTranslation('settings')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.workspaceAgents')
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="server.workspaceAgents" query={settings} />
  const on = settings.data?.agents_enabled
  const store = (next: boolean) =>
    void save(() => change({ agents_enabled: next }), {
      undo: next ? () => change({ agents_enabled: false }) : undefined,
      keepOpen: true,
    })
  return (
    <>
      <SwitchLine
        id="server.workspaceAgents"
        value={on === undefined ? undefined : t(`serverAgents.agents.${on ? 'on' : 'off'}`)}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverAgents.agents.title')}
        confirmLabel={t('serverAgents.agents.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverAgents.agents.body')}</p>
      </Ask>
    </>
  )
}

function ConnectionLine() {
  const { t } = useTranslation('settings')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.mcp')
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="server.mcp" query={settings} />
  const on = settings.data?.mcp_enabled
  const store = (next: boolean) =>
    void save(() => change({ mcp_enabled: next }), {
      undo: next ? () => change({ mcp_enabled: false }) : undefined,
      keepOpen: true,
    })
  return (
    <>
      <SwitchLine
        id="server.mcp"
        value={on === undefined ? undefined : t(`serverAgents.mcp.${on ? 'on' : 'off'}`)}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverAgents.mcp.title')}
        confirmLabel={t('serverAgents.mcp.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverAgents.mcp.body')}</p>
      </Ask>
    </>
  )
}
