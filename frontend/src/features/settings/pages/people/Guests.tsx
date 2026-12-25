import { useQueries, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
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
import { cn } from '@/lib/cn'
import { Ask, Item, Items, LineFailed, touch } from '../pieces'
import { firstName, useRefreshPeople, useUpdateMember } from './data'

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
          <GuestItem
            key={guest.user_id}
            guest={guest}
            where={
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

/** A guest: where they are, and how to keep them out for a while or for good. */
function GuestItem({ guest, where }: { guest: Member; where: string }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const refresh = useRefreshPeople()
  const update = useUpdateMember(guest.user_id)
  const { save, saving } = useSaveLine('ws.guests')
  const [asking, setAsking] = useState<'suspend' | 'remove' | null>(null)
  // The words stay while the dialog fades away.
  const [last, setLast] = useState<'suspend' | 'remove'>('suspend')
  const name = firstName(guest.name)
  const suspended = guest.status !== 'active'
  const ask = (what: 'suspend' | 'remove') => {
    setLast(what)
    setAsking(what)
  }
  const reactivate = () => update({ status: 'active' })
  const suspend = () => update({ status: 'suspended' })
  const drop = async () => {
    await unwrap(
      api.DELETE('/api/v1/workspaces/{workspace_id}/members/{user_id}', {
        params: { path: { workspace_id: workspace.id, user_id: guest.user_id } },
      }),
    )
    await refresh()
  }
  return (
    <Item
      icon={<Avatar name={guest.name} userId={guest.user_id} decorative />}
      title={guest.name}
      sub={
        guest.account_active
          ? suspended
            ? t('wsPeople.guests.suspended', { where })
            : where
          : t('wsPeople.guests.blocked', { where })
      }
      end={
        <>
          <Button
            size="sm"
            className={touch}
            disabled={saving}
            aria-label={t(
              suspended ? 'wsPeople.guests.reactivateNamed' : 'wsPeople.guests.suspendNamed',
              { name: guest.name },
            )}
            onClick={() => (suspended ? void save(reactivate, { keepOpen: true }) : ask('suspend'))}
          >
            {t(suspended ? 'wsPeople.person.reactivate' : 'wsPeople.person.suspend')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={cn('text-danger-text', touch)}
            disabled={saving}
            aria-label={t('wsPeople.guests.removeNamed', { name: guest.name })}
            onClick={() => ask('remove')}
          >
            {t('wsPeople.guests.remove')}
          </Button>
          <Ask
            open={asking !== null}
            onOpenChange={(open) => (open ? null : setAsking(null))}
            title={t(`wsPeople.ask.${last}.title`, { name })}
            confirmLabel={t(`wsPeople.person.${last}`)}
            destructive
            onConfirm={() => {
              setAsking(null)
              void save(last === 'remove' ? drop : suspend, { keepOpen: true })
            }}
          >
            <p>{t(`wsPeople.guests.${last}Body`)}</p>
          </Ask>
        </>
      }
    />
  )
}
