import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import { useWorkspaceRules, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { usePageState, useSaveLine } from '../lines/context'
import { Choices } from '../lines/controls'
import { Advanced, Line, Section, SwitchLine } from '../lines/Line'
import { useLineName } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import { AtlassianLine } from './chat/AtlassianLine'
import { BotsLine } from './chat/BotsLine'
import { CallHostsLine, CallLogLine, CallRoomsLine, CallsLine } from './chat/Calls'
import type { CallMode } from './chat/Calls'
import { EmojiLine } from './chat/EmojiLine'
import { GroupsLine } from './chat/GroupsLine'
import { useChangeSettings } from './chat/settings'
import type { ChatSettings } from './chat/settings'
import { LegalHoldLine, RetentionLine } from './chat/RetentionLines'
import { SlackLine } from './chat/SlackLine'
import { LineFailed } from './pieces'

export default function ChatPage() {
  return (
    <SettingsPage page="ws.calls">
      <ChatLines />
    </SettingsPage>
  )
}

/** Only who manages the workspace reads its settings; the others read the rules that bind them. */
function useChatSettings(): {
  settings: Partial<ChatSettings> | undefined
  failed: { error: unknown; refetch: () => unknown } | null
} {
  const workspace = useCurrentWorkspace()
  const manages = isAdminRole(workspace.role)
  const settings = useWorkspaceSettings(workspace.id, manages)
  const rules = useWorkspaceRules(workspace.id, !manages && workspace.role !== 'guest')
  const source = manages ? settings : rules
  return { settings: source.data, failed: source.isError ? source : null }
}

function ChatLines() {
  const { t } = useTranslation('settings')
  const { settings, failed } = useChatSettings()
  const workspace = useCurrentWorkspace()
  const { found, open } = usePageState()
  const navigate = useNavigate()
  const location = useLocation()
  // Rooms were chosen before saying where they are: the address, once saved, turns them on.
  const [waiting, setWaiting] = useState<CallMode | null>(
    () => (location.state as { calls?: CallMode } | null)?.calls ?? null,
  )
  // Closing the address without saving it leaves the calls as they are.
  const [shown, setShown] = useState(open)
  if (open !== shown) {
    setShown(open)
    if (shown === 'ws.callRooms') setWaiting(null)
  }
  function askForRooms(mode: CallMode) {
    setWaiting(mode)
    void navigate(settingsPaths.workspace(workspace.slug, 'calls', 'ws.callRooms'), {
      state: { calls: mode },
      replace: !found,
    })
  }
  return (
    <>
      <Section title={t('wsChat.sections.inside')}>
        {failed ? (
          <LineFailed id="ws.calls" query={failed} />
        ) : (
          <>
            <CallsLine settings={settings} onNeedsRooms={askForRooms} />
            <LinkPreviewsLine settings={settings} />
          </>
        )}
        <EmojiLine everyone={settings?.custom_emoji === 'everyone'} />
        {failed ? null : <EmojiWhoLine settings={settings} />}
        <GroupsLine />
      </Section>
      <Section title={t('wsChat.sections.outside')}>
        {failed ? (
          <LineFailed id="ws.outsideText" query={failed} />
        ) : (
          <>
            <OutsideTextLine settings={settings} />
            <OutsideDefaultLine settings={settings} />
          </>
        )}
      </Section>
      <Section title={t('wsChat.sections.history')}>
        <RetentionLine />
        {failed ? null : <LegalHoldLine settings={settings} />}
        <SlackLine />
        <AtlassianLine />
      </Section>
      <Advanced>
        {failed ? (
          <LineFailed id="ws.callRooms" query={failed} />
        ) : (
          <>
            <CallRoomsLine settings={settings} waiting={waiting} onSaved={() => setWaiting(null)} />
            <CallHostsLine settings={settings} />
            <CallLogLine settings={settings} />
          </>
        )}
        <BotsLine />
        {failed ? null : <BotPreviewsLine settings={settings} />}
      </Advanced>
    </>
  )
}

export interface SettingsLineProps {
  settings: Partial<ChatSettings> | undefined
}

function LinkPreviewsLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const { save } = useSaveLine('ws.linkPreviews')
  const change = useChangeSettings()
  const on = settings?.link_previews
  return (
    <SwitchLine
      id="ws.linkPreviews"
      value={on === undefined ? undefined : t(`wsChat.linkPreviews.${on ? 'on' : 'off'}`)}
      checked={Boolean(on)}
      disabled={on === undefined}
      onCheckedChange={(next) =>
        void save(() => change({ link_previews: next }), {
          undo: () => change({ link_previews: !next }),
          keepOpen: true,
        })
      }
    />
  )
}

function BotPreviewsLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const { save } = useSaveLine('ws.botPreviews')
  const change = useChangeSettings()
  const on = settings?.integration_link_previews
  const without = settings?.link_previews === false
  return (
    <SwitchLine
      id="ws.botPreviews"
      value={
        on === undefined ? undefined : t(`wsChat.botPreviews.${on && !without ? 'on' : 'off'}`)
      }
      why={without ? t('wsChat.botPreviews.without') : undefined}
      checked={Boolean(on) && !without}
      disabled={on === undefined || without}
      onCheckedChange={(next) =>
        void save(() => change({ integration_link_previews: next }), {
          undo: () => change({ integration_link_previews: !next }),
          keepOpen: true,
        })
      }
    />
  )
}

function EmojiWhoLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.emojiWho')
  const { save, saving } = useSaveLine('ws.emojiWho')
  const change = useChangeSettings()
  const now = settings?.custom_emoji
  return (
    <Line id="ws.emojiWho" value={now && t(`wsChat.emojiWho.${now}`)}>
      {now ? (
        <Choices<'everyone' | 'admins'>
          label={label}
          value={now}
          disabled={saving}
          onChoose={(next) =>
            void save(() => change({ custom_emoji: next }), {
              undo: () => change({ custom_emoji: now }),
            })
          }
          options={(['everyone', 'admins'] as const).map((value) => ({
            value,
            label: t(`wsChat.emojiWho.${value}`),
          }))}
        />
      ) : null}
    </Line>
  )
}

type Text = 'summary' | 'full'
const TEXTS: Text[] = ['summary', 'full']

function OutsideTextLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.outsideText')
  const { save, saving } = useSaveLine('ws.outsideText')
  const change = useChangeSettings()
  const limit = settings?.notification_text_limit
  const text = settings?.notification_text
  return (
    <Line id="ws.outsideText" value={limit && t(`wsChat.outside.${limit}`)}>
      {limit ? (
        <Choices<Text>
          label={label}
          value={limit}
          disabled={saving}
          onChoose={(next) =>
            void save(
              // Lowering the most that may be shown brings the default down with it.
              () =>
                change({
                  notification_text_limit: next,
                  ...(next === 'summary' ? { notification_text: next } : {}),
                }),
              {
                undo: () => change({ notification_text_limit: limit, notification_text: text }),
              },
            )
          }
          options={TEXTS.map((value) => ({
            value,
            label: t(`wsChat.outside.${value}`),
            hint: t(`wsChat.outside.${value}Hint`),
          }))}
        />
      ) : null}
    </Line>
  )
}

function OutsideDefaultLine({ settings }: SettingsLineProps) {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.outsideDefault')
  const { save, saving } = useSaveLine('ws.outsideDefault')
  const change = useChangeSettings()
  const limited = settings?.notification_text_limit === 'summary'
  const text = limited ? 'summary' : settings?.notification_text
  return (
    <Line
      id="ws.outsideDefault"
      fixed={limited || !text}
      value={text && t(`wsChat.outside.${text}`)}
      why={limited ? t('wsChat.outside.noEffect') : undefined}
    >
      {text ? (
        <Choices<Text>
          label={label}
          value={text}
          disabled={saving}
          onChoose={(next) =>
            void save(() => change({ notification_text: next }), {
              undo: () => change({ notification_text: text }),
            })
          }
          options={TEXTS.map((value) => ({ value, label: t(`wsChat.outside.${value}`) }))}
        />
      ) : null}
    </Line>
  )
}
