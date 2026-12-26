import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type RetentionRule = Required<Omit<Schemas['RetentionRule'], 'days'>> & {
  days: number | null
}
export type RetentionPreview = Schemas['RetentionPreview']
export type ConversationRetention = Schemas['ConversationRetentionOut']

/** What a rule is about: a workspace, or one conversation. */
export interface RetentionTarget {
  kind: 'workspace' | 'conversation'
  id: string
}

export const retentionKeys = {
  all: ['retention'] as const,
  one: (target: RetentionTarget) => ['retention', target.kind, target.id] as const,
}

export function ruleOf(rule: RetentionRule): RetentionRule {
  const { days, keep_pinned, keep_saved, keep_used } = rule
  return { days, keep_pinned, keep_saved, keep_used }
}

/** Whether `next` deletes messages that `now` keeps: such a change is confirmed by typing. */
export function deletesMore(next: RetentionRule, now: RetentionRule): boolean {
  if (next.days === null) return false
  if (now.days === null || next.days < now.days) return true
  return (['keep_pinned', 'keep_saved', 'keep_used'] as const).some(
    (kept) => now[kept] && !next[kept],
  )
}

export function useWorkspaceRetention(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: retentionKeys.one({ kind: 'workspace', id: workspaceId }),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/retention', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
  })
}

export function useConversationRetention(conversationId: string) {
  return useQuery({
    queryKey: retentionKeys.one({ kind: 'conversation', id: conversationId }),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/retention', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    staleTime: 5 * 60_000,
  })
}

/** What a rule would delete today. `rule` null: the one of the workspace. */
export function useRetentionPreview(target: RetentionTarget, rule: RetentionRule | null) {
  return useQuery({
    queryKey: [...retentionKeys.one(target), 'preview', rule],
    queryFn: () =>
      target.kind === 'workspace'
        ? unwrap(
            api.POST('/api/v1/workspaces/{workspace_id}/retention/preview', {
              params: { path: { workspace_id: target.id } },
              body: rule!,
            }),
          )
        : unwrap(
            api.POST('/api/v1/conversations/{conversation_id}/retention/preview', {
              params: { path: { conversation_id: target.id } },
              body: { rule },
            }),
          ),
    gcTime: 0,
  })
}

export function useSetRetention(target: RetentionTarget) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ rule, confirm }: { rule: RetentionRule | null; confirm?: string }) => {
      if (target.kind === 'workspace') {
        await unwrap(
          api.PUT('/api/v1/workspaces/{workspace_id}/retention', {
            params: { path: { workspace_id: target.id } },
            body: { ...rule!, confirm },
          }),
        )
      } else {
        await unwrap(
          api.PUT('/api/v1/conversations/{conversation_id}/retention', {
            params: { path: { conversation_id: target.id } },
            body: { rule, confirm },
          }),
        )
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: retentionKeys.all }),
  })
}
