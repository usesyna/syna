import { Command } from 'cmdk'
import { Hash, Lock, Search } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { veilClasses } from '@/components/ui/Dialog'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useConversations } from '../api'
import { conversationTitle, peerOf } from '../names'
import { usePeopleDirectory } from '../people'
import { unreadOf } from '../sidebar/ConversationsSection'

/** "Go to conversation": every conversation by name, the ones waiting first. */
export function SwitcherDialog({
  workspace,
  onClose,
}: {
  workspace: Workspace
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const people = usePeopleDirectory()
  const conversations = useConversations(workspace.id).data
  const sorted = useMemo(
    () =>
      [...(conversations ?? [])]
        .filter((item) => !item.archived_at)
        .sort(
          (a, b) =>
            Number(unreadOf(b).unread) - Number(unreadOf(a).unread) ||
            (b.last_message_at ?? '').localeCompare(a.last_message_at ?? ''),
        ),
    [conversations],
  )
  return (
    <DialogPrimitive.Root open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            'glass-modal fixed top-[12vh] left-1/2 z-(--z-modal) w-140 max-w-[calc(100vw-2rem)] -translate-x-1/2 overflow-hidden rounded-xl text-sm text-fg outline-none',
            'data-[state=open]:anim-rise data-[state=closed]:anim-exit',
          )}
        >
          <DialogPrimitive.Title className="sr-only">{t('palette.switch')}</DialogPrimitive.Title>
          <Command label={t('palette.switch')}>
            <div className="flex items-center gap-2 border-b border-glass-divider px-4">
              <Search aria-hidden className="text-fg-subtle" />
              <Command.Input
                autoFocus
                placeholder={t('switcher.placeholder')}
                className="h-12 flex-1 bg-transparent text-md outline-none placeholder:text-fg-subtle"
              />
            </div>
            <Command.List className="max-h-96 overflow-y-auto p-1.5">
              <Command.Empty className="px-3 py-6 text-sm text-fg-subtle">
                {t('switcher.empty')}
              </Command.Empty>
              {sorted.map((conversation) => {
                const title = conversationTitle(conversation, people, t)
                const { count, unread } = unreadOf(conversation)
                return (
                  <Command.Item
                    key={conversation.id}
                    value={`${title} ${conversation.id}`}
                    onSelect={() => {
                      onClose()
                      void navigate(paths.conversation(workspace.slug, conversation.id))
                    }}
                    className="flex h-9 cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-sm data-[selected=true]:bg-glass-accent"
                  >
                    {conversation.kind !== 'channel' ? (
                      <Avatar
                        name={title}
                        userId={peerOf(conversation, people.me)}
                        size="xs"
                        decorative
                      />
                    ) : conversation.is_private ? (
                      <Lock aria-hidden className="text-fg-subtle" />
                    ) : (
                      <Hash aria-hidden className="text-fg-subtle" />
                    )}
                    <span className={unread ? 'font-semibold' : 'font-medium text-fg-muted'}>
                      {title}
                    </span>
                    {count ? <Count value={count} tone="accent" className="ml-auto" /> : null}
                  </Command.Item>
                )
              })}
            </Command.List>
          </Command>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
