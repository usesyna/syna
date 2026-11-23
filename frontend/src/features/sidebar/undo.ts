import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import {
  clearRedoOffers,
  offerTime,
  offerUndo,
  settleOffer,
  takeOffer,
} from '@/features/databases/undoOffer'
import type { ReplayAction } from '@/features/databases/undoOffer'
import { guardHistoryResponse, historyOwnerKey } from '@/lib/historyOwner'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import type { HistoryDirection } from '@/lib/historyShortcut'
import { useToastHandle } from '@/lib/toast'

export const SIDEBAR_UNDO_SCOPE = 'sidebar'
const busy = new Set<string>()

export function useSidebarUndo(workspaceId?: string) {
  const { t } = useTranslation('sidebar')
  const client = useQueryClient()
  const { show, dismiss } = useToastHandle()
  return useCallback(
    (message: { title: string; description?: string }, restore: ReplayAction) => {
      const scope = sidebarUndoKey(client, workspaceId)
      const active = historyOwnerKey(client)
      clearRedoOffers(scope)

      const replay = (action: ReplayAction, direction: HistoryDirection) => async () => {
        if (
          busy.has(scope) ||
          sidebarUndoKey(client, workspaceId) !== scope ||
          historyOwnerKey(client) !== active
        )
          return
        const isCurrent = guardHistoryResponse(client)
        busy.add(scope)
        try {
          const next = await action()
          if (!isCurrent()) return
          if (next === false) show({ tone: 'error', title: t('toast.undoConflict') })
          else {
            if (typeof next === 'function')
              offerUndo(
                scope,
                replay(next, direction === 'undo' ? 'redo' : 'undo'),
                () => {},
                direction === 'undo' ? 'redo' : 'undo',
              )
            show({ title: t(direction === 'undo' ? 'toast.undone' : 'toast.redone') })
          }
        } catch (error) {
          if (!isCurrent()) return
          const title =
            isApiError(error) && error.status < 500
              ? String(error.code).endsWith('.widening_confirmation_required')
                ? t('toast.undoWouldWiden')
                : t('toast.undoConflict')
              : t('toast.undoFailed')
          show({ tone: 'error', title })
        } finally {
          busy.delete(scope)
        }
      }

      let used = false
      const run = () => {
        if (used || busy.has(scope)) return
        used = true
        settleOffer(run)
        dismiss(toast)
        void replay(restore, 'undo')()
      }
      const toast = show({
        ...message,
        action: { label: t('toast.undo'), onClick: run },
        onDismiss: () => settleOffer(run),
      })
      offerUndo(scope, run, () => dismiss(toast))
    },
    [client, dismiss, show, t, workspaceId],
  )
}

export function sidebarUndoKey(client: ReturnType<typeof useQueryClient>, workspaceId?: string) {
  return `${SIDEBAR_UNDO_SCOPE}:${historyOwnerKey(client, workspaceId)}`
}

export function useSidebarUndoShortcut(workspaceId?: string) {
  const client = useQueryClient()
  useHistoryShortcut(
    SIDEBAR_UNDO_SCOPE,
    (direction) => {
      const scope = sidebarUndoKey(client, workspaceId)
      const at = busy.has(scope) ? null : offerTime(scope, direction)
      return at === null ? null : { at, run: () => takeOffer(scope, direction) }
    },
    { fallback: true },
  )
}
