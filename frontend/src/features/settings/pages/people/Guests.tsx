import { useQueries, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { conversationKeys, useConversations } from '@/features/conversations/api'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsKeys, useWorkspaceSettings } from '../../api'
import type { WorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { Item, Items, LineFailed } from '../pieces'

type Mode = WorkspaceSettings['guests']

/** Past this many channels, asking each one who is in it costs more than the answer is worth. */
const ASKED_CHANNELS = 40

/** Who may invite people from outside, and the ones there are. Only for who manages it. */
export function GuestsLine() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const label = useLineName()('ws.guests')
  const settings = useWorkspaceSettings(workspace.id)
  const guests = useMembers(workspace.id).data?.filter((member) => member.role === 'guest') ?? []
  const { save, saving } = useSaveLine('ws.guests')
  if (settings.isError) return <LineFailed id="ws.guests" query={settings} />
  const now = settings.data?.guests

  const change = async (mode: Mode) => {
    const saved = await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
        params: { path: { workspace_id: workspace.id } },
        body: { guests: mode },
      }),
    )
    queryClient.setQueryData(settingsKeys.settings(workspace.id), saved)
    // The workspace carries the setting to the conversations.
    await queryClient.invalidateQueries({ queryKey: queryKeys.me })
  }

  return (
    <Line id="ws.guests" value={now && t(`wsPeople.guests.${now}`)}>
      <div className="grid gap-3">
        <Choices<Mode>
          label={label}
          value={now ?? null}
          disabled={saving || !now}
          onChoose={(mode) => void save(() => change(mode), { undo: now && (() => change(now)) })}
          options={[
            { value: 'off', label: t('wsPeople.guests.off'), hint: t('wsPeople.guests.offHint') },
            { value: 'admins', label: t('wsPeople.guests.admins') },
            {
              value: 'managers',
              label: t('wsPeople.guests.managers'),
              hint: t('wsPeople.guests.managersHint'),
            },
          ]}
        />
        <Help>{t('wsPeople.guests.help')}</Help>
        {guests.length ? <GuestList guests={guests} /> : null}
      </div>
    </Line>
  )
}

function GuestList({ guests }: { guests: Member[] }) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const channels = (useConversations(workspace.id).data ?? []).filter(
    (one) => one.kind === 'channel' && !one.archived_at && one.workspace_id === workspace.id,
  )
  const asked = channels.length > ASKED_CHANNELS ? [] : channels
  const members = useQueries({
    queries: asked.map((channel) => ({
      queryKey: conversationKeys.members(channel.id),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/conversations/{conversation_id}/members', {
            params: { path: { conversation_id: channel.id } },
          }),
        ),
      staleTime: 60_000,
    })),
  })
  return (
    <Items label={t('wsPeople.guests.now')}>
      {guests.map((guest) => {
        const inside = asked.filter((_, index) =>
          members[index]?.data?.some((member) => member.user_id === guest.user_id),
        )
        return (
          <Item
            key={guest.user_id}
            icon={<Avatar name={guest.name} userId={guest.user_id} decorative />}
            title={guest.name}
            sub={
              inside.length
                ? t('wsPeople.guests.channels', {
                    count: inside.length,
                    company: guest.email,
                    channels: joinNames(
                      inside.map((channel) => `#${channel.name}`),
                      i18n.language,
                    ),
                  })
                : guest.email
            }
          />
        )
      })}
    </Items>
  )
}
