import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Conversation } from '../api'
import type { Outgoing } from '../composer/Composer'
import { globalKeys, scheduleGlobalMessage, withGlobalAttachments } from '../global/api'
import type { PrepareAttachments } from '../global/api'
import { scheduledKeys, useSchedule } from './api'
import { formatMoment } from './time'
import { useWorkspaceZone } from './useZone'

/** Schedules what the composer holds; says what happened. True when it was scheduled. */
export function useScheduleSender(
  conversation: Conversation,
  rootId: string | null,
  globalAnchor?: string,
) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const queryClient = useQueryClient()
  const { zone } = useWorkspaceZone(conversation.workspace_id)
  const schedule = useSchedule(conversation.id, conversation.workspace_id)

  const send = useCallback(
    async (message: Outgoing, at: Date, prepare: PrepareAttachments, isCurrent: () => boolean) => {
      try {
        const payload = {
          body: message.body,
          attachment_ids: message.attachments.map((item) => item.id),
          broadcast: message.broadcast,
          send_at: at.toISOString(),
          thread_root_id: rootId,
        }
        const row = globalAnchor
          ? message.attachments.length && !rootId
            ? (
                await withGlobalAttachments(globalAnchor, prepare, (destination, attachmentIds) =>
                  scheduleGlobalMessage(globalAnchor, {
                    ...payload,
                    attachment_ids: attachmentIds,
                    attachment_conversation_id: destination,
                  }),
                )
              ).result
            : await scheduleGlobalMessage(globalAnchor, payload)
          : await schedule.mutateAsync(payload)
        if (!isCurrent()) return true
        if (globalAnchor) {
          void queryClient.invalidateQueries({ queryKey: scheduledKeys.list(row.workspace_id) })
          void queryClient.invalidateQueries({ queryKey: globalKeys.threads })
        }
        const slug =
          workspaces.find((entry) => entry.id === row.workspace_id)?.slug ?? workspace.slug
        notify({
          title: t('scheduled.done', { when: formatMoment(at, zone, i18n.language) }),
          action: {
            label: t('scheduled.view'),
            onClick: () => void navigate(paths.conversations(slug, 'scheduled')),
          },
        })
        return true
      } catch (error) {
        if (isCurrent())
          notify({ tone: 'error', title: t('scheduled.failed'), description: errorMessage(error) })
        return false
      }
    },
    [
      globalAnchor,
      schedule,
      rootId,
      queryClient,
      notify,
      t,
      i18n.language,
      zone,
      navigate,
      workspace.slug,
      workspaces,
    ],
  )
  return { zone, send }
}
