import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Conversation } from '../api'
import type { Outgoing } from '../composer/Composer'
import { useSchedule } from './api'
import { formatMoment } from './time'
import { useWorkspaceZone } from './useZone'

/** Schedules what the composer holds; says what happened. True when it was scheduled. */
export function useScheduleSender(conversation: Conversation, rootId: string | null) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const { zone } = useWorkspaceZone(conversation.workspace_id)
  const schedule = useSchedule(conversation.id, conversation.workspace_id)

  const send = useCallback(
    async (message: Outgoing, at: Date): Promise<boolean> => {
      try {
        await schedule.mutateAsync({
          body: message.body,
          attachment_ids: message.attachments.map((item) => item.id),
          broadcast: message.broadcast,
          send_at: at.toISOString(),
          thread_root_id: rootId,
        })
        notify({
          title: t('scheduled.done', { when: formatMoment(at, zone, i18n.language) }),
          action: {
            label: t('scheduled.view'),
            onClick: () => void navigate(paths.conversations(workspace.slug, 'scheduled')),
          },
        })
        return true
      } catch (error) {
        notify({ tone: 'error', title: t('scheduled.failed'), description: errorMessage(error) })
        return false
      }
    },
    [schedule, rootId, notify, t, i18n.language, zone, navigate, workspace.slug],
  )
  return { zone, send }
}
