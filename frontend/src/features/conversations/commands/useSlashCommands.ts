import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useUpdateConversation, useSetPreferences, conversationKeys } from '../api'
import type { Conversation } from '../api'
import { useConversationDialogs } from '../manage/dialogs'
import { invokeCommand, useBotCommands } from './api'
import { addLine } from './ephemeral'
import { mergeCommands, parseCommand, withShrug } from './parse'
import type { CommandInfo } from './parse'

/** What running the text of a composer came to. */
export type RunResult =
  /** The command did its work: empty the composer. */
  | { kind: 'done' }
  /** Not a command after all, or one that turns into text: send this body. */
  | { kind: 'send'; body: string }
  /** Nothing happened and the text stays, so the person can change it. */
  | { kind: 'keep' }

const BUILT_IN = ['help', 'shrug', 'topic', 'mute', 'status'] as const

/**
 * The commands a conversation offers (a few built in, and those of its bots)
 * and the way to run what was typed. Answers that are for the person alone
 * appear as quiet lines under the messages.
 */
export function useSlashCommands(conversation: Conversation, rootId: string | null) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const queryClient = useQueryClient()
  const dialogs = useConversationDialogs()
  const update = useUpdateConversation(conversation.id)
  const preferences = useSetPreferences(conversation.id)
  // Anyone in the conversation can use what its bots offer; someone only looking cannot.
  const member = Boolean(conversation.membership)
  const fromBots = useBotCommands(conversation.id, member)

  const builtin = useMemo<CommandInfo[]>(
    () =>
      BUILT_IN.filter((name) => name !== 'topic' || conversation.kind === 'channel').map(
        (name) => ({
          name,
          description: t(`commands.builtin.${name}.description`),
          hint: t(`commands.builtin.${name}.hint`, { defaultValue: '' }),
          source: 'builtin' as const,
        }),
      ),
    [conversation.kind, t],
  )

  const commands = useMemo(
    () =>
      mergeCommands(
        builtin,
        (fromBots.data ?? []).map((command) => ({
          name: command.name,
          description: command.description,
          hint: command.argument_hint,
          source: 'bot' as const,
          botName: command.bot.name,
          botAvatar: command.bot.avatar,
        })),
      ),
    [builtin, fromBots.data],
  )

  const say = useCallback(
    (
      body: string,
      extra: { tone?: 'note' | 'problem'; action?: { label: string; run: () => void } } = {},
    ) =>
      addLine({
        conversationId: conversation.id,
        threadRootId: rootId,
        from: '',
        body,
        ...extra,
      }),
    [conversation.id, rootId],
  )

  const run = useCallback(
    async (text: string, sendAsMessage: () => void): Promise<RunResult> => {
      const parsed = parseCommand(text)
      if (!parsed) return { kind: 'send', body: text }
      const { name, args } = parsed
      const known = commands.find((command) => command.name === name)

      if (known?.source === 'builtin') {
        switch (name) {
          case 'shrug':
            return { kind: 'send', body: withShrug(args) }
          case 'help': {
            const listed = commands
              .map(
                (command) =>
                  `/${command.name}${command.hint ? ` ${command.hint}` : ''}: ${command.description}`,
              )
              .join('\n')
            say(`${t('commands.helpTitle')}\n${listed}`)
            return { kind: 'done' }
          }
          case 'status':
            dialogs.open('status')
            return { kind: 'done' }
          case 'mute': {
            if (!member) {
              say(t('commands.notMember'), { tone: 'problem' })
              return { kind: 'keep' }
            }
            const muted = Boolean(conversation.membership?.muted)
            try {
              await preferences.mutateAsync({ muted: !muted })
              say(muted ? t('commands.unmuted') : t('commands.muted'))
              return { kind: 'done' }
            } catch (error) {
              say(errorMessage(error), { tone: 'problem' })
              return { kind: 'keep' }
            }
          }
          case 'topic': {
            if (!args) {
              say(
                t('commands.topicCurrent', {
                  topic: conversation.topic || t('commands.topicNone'),
                }),
              )
              return { kind: 'done' }
            }
            if (!conversation.can_manage) {
              say(t('commands.topicManagers'), { tone: 'problem' })
              return { kind: 'keep' }
            }
            try {
              await update.mutateAsync({ topic: args })
              notify({ title: t('commands.topicSet') })
              return { kind: 'done' }
            } catch (error) {
              say(errorMessage(error), { tone: 'problem' })
              return { kind: 'keep' }
            }
          }
        }
      }

      try {
        const invoked = await invokeCommand(conversation.id, text.trim(), rootId)
        // The bot answers on its own time: say so, and let the answer replace this line.
        addLine({
          conversationId: conversation.id,
          threadRootId: rootId,
          from: invoked.bot.name,
          body: t('commands.waiting', { command: invoked.command, bot: invoked.bot.name }),
          until: Date.now() + 15_000,
          invocationId: invoked.invocation_id,
        })
        return { kind: 'done' }
      } catch (error) {
        if (isApiError(error) && error.code === 'command.unknown') {
          say(t('commands.unknown', { name }), {
            tone: 'problem',
            action: { label: t('commands.sendAsMessage'), run: sendAsMessage },
          })
        } else if (isApiError(error) && error.code === 'command.bot_not_member') {
          say(t('commands.botNotMember', { name, bot: known?.botName ?? '' }), { tone: 'problem' })
        } else if (isApiError(error) && error.code === 'bot.inactive') {
          say(t('commands.botInactive', { name, bot: known?.botName ?? '' }), { tone: 'problem' })
        } else {
          say(errorMessage(error), { tone: 'problem' })
        }
        void queryClient.invalidateQueries({ queryKey: ['messaging', 'commands', conversation.id] })
        void queryClient.invalidateQueries({ queryKey: conversationKeys.one(conversation.id) })
        return { kind: 'keep' }
      }
    },
    [
      commands,
      conversation,
      rootId,
      member,
      say,
      t,
      dialogs,
      preferences,
      update,
      notify,
      queryClient,
    ],
  )

  return { commands, run }
}
