import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { connectionCall, sourceKeys, storeConnection, syncConnection } from './api'
import type { Connection } from './api'

export type Op = 'sync' | 'full' | 'pause' | 'resume' | 'retry'

function call(connection: Connection, op: Op): Promise<Connection> {
  switch (op) {
    case 'sync':
      return syncConnection(connection.id, false)
    case 'full':
      return syncConnection(connection.id, true)
    default:
      return connectionCall(connection.id, op)
  }
}

/** What the change looks like before the server answers. */
function optimistic(connection: Connection, op: Op): Connection {
  switch (op) {
    case 'pause':
      return {
        ...connection,
        state: 'paused',
        health: { ...connection.health, sentence: 'Paused: nothing is imported.' },
      }
    case 'resume':
      return { ...connection, state: 'active' }
    default:
      return { ...connection, health: { ...connection.health, running: true } }
  }
}

/**
 * Sync, pause, resume and retry, with the change shown at once and taken back
 * if the server refuses it. Pausing and resuming offer an undo.
 */
export function useConnectionOps() {
  const { t } = useTranslation('sources')
  const queryClient = useQueryClient()
  const notify = useToast()

  const mutation = useMutation({
    mutationFn: ({ connection, op }: { connection: Connection; op: Op; undo?: boolean }) =>
      call(connection, op),
    onMutate: async ({ connection, op }) => {
      await queryClient.cancelQueries({ queryKey: sourceKeys.list(connection.workspace_id) })
      await queryClient.cancelQueries({ queryKey: sourceKeys.one(connection.id) })
      storeConnection(queryClient, optimistic(connection, op))
      return { previous: connection }
    },
    onError: (error, { op }, context) => {
      if (context) storeConnection(queryClient, context.previous)
      notify({ tone: 'error', title: t(`ops.failed.${op}`), description: errorMessage(error) })
    },
    onSuccess: (connection, { op, undo }) => {
      storeConnection(queryClient, connection)
      void queryClient.invalidateQueries({ queryKey: sourceKeys.runs(connection.id) })
      void queryClient.invalidateQueries({
        queryKey: sourceKeys.overview(connection.workspace_id),
      })
      if (undo) return
      const reverse: Op | undefined =
        op === 'pause' ? 'resume' : op === 'resume' ? 'pause' : undefined
      notify({
        title: t(`ops.done.${op}`, { name: connection.name }),
        action: reverse
          ? {
              label: t('ops.undo'),
              onClick: () => mutation.mutate({ connection, op: reverse, undo: true }),
            }
          : undefined,
      })
    },
  })

  return {
    run: (connection: Connection, op: Op) => mutation.mutate({ connection, op }),
    pending: mutation.isPending ? mutation.variables : undefined,
  }
}
