import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { useBotConversations, useBots, useSetBotActive } from '@/features/bots/api'
import type { Bot } from '@/features/bots/api'
import { botError } from '@/features/bots/errors'
import { AuthorAvatar } from '@/features/conversations/message/author'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Item, Items, LineFailed, touch, useAccessTo } from '../pieces'
import { BotDialog } from './BotDialog'

export function BotsLine() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const bots = useBots(workspace.id)
  const shown = useAccessTo('ws.bots') !== 'hidden'
  const [editing, setEditing] = useState<string | 'new' | null>(null)
  if (!shown) return null
  if (bots.isError) return <LineFailed id="ws.bots" query={bots} />
  // Agents have a page of their own.
  const list = bots.data?.filter((item) => !item.is_agent)
  const bot = list?.find((item) => item.id === editing)
  return (
    <>
      <Line
        id="ws.bots"
        value={
          list &&
          (list.length
            ? joinNames(
                list.map((item) => item.name),
                i18n.language,
              )
            : t('wsChat.bots.none'))
        }
      >
        <div className="grid gap-3">
          {list?.length ? (
            <Items>
              {list.map((item) => (
                <BotItem key={item.id} bot={item} onEdit={() => setEditing(item.id)} />
              ))}
            </Items>
          ) : null}
          <Button className={`justify-self-start ${touch}`} onClick={() => setEditing('new')}>
            <Plus aria-hidden />
            {t('wsChat.bots.create')}
          </Button>
        </div>
      </Line>
      {editing === 'new' ? (
        <BotDialog bot={null} onClose={() => setEditing(null)} />
      ) : bot ? (
        <BotDialog key={bot.id} bot={bot} onClose={() => setEditing(null)} />
      ) : null}
    </>
  )
}

function BotItem({ bot, onEdit }: { bot: Bot; onEdit: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tBots } = useTranslation('bots')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const conversations = useBotConversations(bot.id)
  const setActive = useSetBotActive(workspace.id, bot.id)
  const channels = conversations.data?.filter((item) => item.kind === 'channel').length

  async function flip(active: boolean, undoable: boolean) {
    try {
      await setActive.mutateAsync(active)
      notify({
        title: t(`wsChat.bots.${active ? 'isOn' : 'isOff'}`, { name: bot.name }),
        action: undoable
          ? { label: t('page.undo'), onClick: () => void flip(!active, false) }
          : undefined,
      })
    } catch (error) {
      notify({ tone: 'error', title: botError(error, tBots) })
    }
  }

  const where =
    channels === undefined
      ? null
      : channels
        ? t('wsChat.bots.channels', { count: channels })
        : t('wsChat.bots.nowhere')
  return (
    <Item
      icon={
        <AuthorAvatar
          size="sm"
          author={{ kind: 'bot', name: bot.name, icon: bot.avatar, userId: bot.user_id }}
        />
      }
      title={bot.name}
      sub={[bot.description.trim().replace(/\.$/, ''), where].filter(Boolean).join('. ')}
      end={
        <>
          <Button
            size="sm"
            variant="ghost"
            className={touch}
            aria-label={t('wsChat.bots.editNamed', { name: bot.name })}
            onClick={onEdit}
          >
            {t('wsChat.bots.edit')}
          </Button>
          <span className="grid place-items-center max-[760px]:size-11">
            <Switch
              checked={bot.active}
              disabled={setActive.isPending}
              aria-label={t('wsChat.bots.onNamed', { name: bot.name })}
              onCheckedChange={(next) => void flip(next, true)}
            />
          </span>
        </>
      }
    />
  )
}
