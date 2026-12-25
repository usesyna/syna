import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { useAgentActivity, useClientConfig } from '@/features/agents/api'
import { ClaudeApproval } from '@/features/agents/ClaudeApproval'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useSearching } from '../lines/context'
import { ActionLine, Advanced, Line, Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { BookmarkletLine, CaptureKeysLine, ForwardLine } from './apps/CaptureLines'
import { ConnectDialog } from './apps/ConnectDialog'
import type { ConnectStart } from './apps/ConnectDialog'
import { ConnectedApps } from './apps/ConnectedApps'
import { KeyDialog } from './apps/KeyDialog'
import { AgentLogLine, DisconnectedLine } from './apps/LogLines'
import { ServerGuide } from './apps/ServerGuide'
import { GoToServer } from './apps/ServerOff'
import { LineFailed, touch } from './pieces'

const APPROVE = '#approve='

/**
 * What acts for the person: assistants, keys and the ways to save on the fly. The address
 * `/connect` is this page with the dialog to connect open, and `#approve=` the last step of
 * Claude Code, which its installer opens from the terminal.
 */
export default function AppsPage() {
  const { hash } = useLocation()
  // Inside the provider of the fresh code, which `SettingsPage` holds.
  return (
    <SettingsPage page="you.tokens" start={hash === '#agent-activity' ? 'you.agentLog' : undefined}>
      <Lines />
    </SettingsPage>
  )
}

function Lines() {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const config = useClientConfig()
  const activity = useAgentActivity()
  const admin = useMe().data?.user.is_instance_admin ?? false
  const [connecting, setConnecting] = useState<ConnectStart | null>(null)
  const [makingKey, setMakingKey] = useState(false)
  const [logOf, setLogOf] = useState('')
  const off = config.data?.enabled === false
  return (
    <>
      <Section title={t('youApps.sections.connected')}>
        {config.isError ? (
          <LineFailed id="you.connect" query={config} />
        ) : off ? (
          <ActionLine
            id="you.connect"
            value={t('youApps.connect.off')}
            action={admin ? <GoToServer /> : null}
          />
        ) : (
          <ActionLine
            id="you.connect"
            value={t('youApps.connect.value')}
            action={
              <Button variant="primary" className={touch} onClick={() => setConnecting({})}>
                {t('youApps.connect.action')}
              </Button>
            }
          />
        )}
        {/* A key keeps working outside the assistants: it can be disconnected all the same. */}
        <ConnectedApps
          activity={activity}
          hideEmpty={off}
          onChangeHooks={(token) => setConnecting({ client: 'claude-code', token })}
          onSeeLog={setLogOf}
        />
        <AgentLogLine activity={activity} startToken={logOf} />
      </Section>
      <Section title={t('youApps.sections.capture')}>
        <BookmarkletLine />
        <ForwardLine />
      </Section>
      <Advanced>
        <ActionLine
          id="you.newKey"
          value={t('youApps.key.value')}
          action={
            <Button className={touch} onClick={() => setMakingKey(true)}>
              {t('youApps.key.action')}
            </Button>
          }
        />
        <CaptureKeysLine />
        <DisconnectedLine activity={activity} />
        <ActionLine
          id="you.skill"
          value={t('youApps.skill.value')}
          why={t('youApps.skill.why')}
          action={
            <Button asChild className={touch}>
              <a
                href="/api/v1/mcp/claude-code/skill"
                download
                onClick={() => notify({ title: t('youApps.skill.done') })}
              >
                {t('youApps.skill.action')}
              </a>
            </Button>
          }
        />
        <Line id="you.serverGuide" value={t('youApps.serverGuide.value')} full>
          <ServerGuide />
        </Line>
      </Advanced>
      {connecting ? (
        <ConnectDialog start={connecting} onClose={() => setConnecting(null)} />
      ) : (
        <AskedByAddress />
      )}
      {makingKey ? <KeyDialog onClose={() => setMakingKey(false)} /> : null}
    </>
  )
}

/** The dialogs an address opens; closing them leaves the plain page. */
function AskedByAddress() {
  const { pathname, hash } = useLocation()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const searching = useSearching()
  if (searching || !pathname.endsWith('/connect')) return null
  const close = () => void navigate(settingsPaths.you('tokens'), { replace: true })
  if (hash.startsWith(APPROVE))
    return <ClaudeApproval key={hash} request={hash.slice(APPROVE.length)} onClose={close} />
  return (
    <ConnectDialog
      start={{
        client: params.get('client'),
        workspace: params.get('workspace'),
        token: params.get('token'),
      }}
      onClose={close}
    />
  )
}
