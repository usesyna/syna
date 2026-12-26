import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'

export type AskTurn = Schemas['AskTurnOut']
export type AskSource = Schemas['AskSourceOut']
export type AskDisagreement = Schemas['AskDisagreement']
export type AskPerson = Schemas['AskPerson']
export type AskRequest = Schemas['AskRequest']
export type Conversation = Schemas['AskConversationOut']
export type ConversationDetail = Schemas['AskConversationDetail']
export type Unanswered = Schemas['AskUnansweredOut']
export type UnansweredStatus = Schemas['AskUnansweredOut']['status']
export type Vote = 'up' | 'down'
export type AskStep = Schemas['AskStepOut']
export type AskProposal = Schemas['AskProposalOut']
export type ProposalPreview = Schemas['AskProposalPreview']
export type ProposalEdits = Schemas['AskProposalEdits']
export type ShownRows = Schemas['AskShownRows']
export type AnswerAction = Schemas['AskAnswerAction']

export const askKeys = {
  all: ['ask'] as const,
  conversations: ['ask', 'conversations'] as const,
  conversation: (id: string) => ['ask', 'conversation', id] as const,
  /** Whether a workspace holds an answer with a readable source; not a list of conversations. */
  verifiedAnswer: (workspaceId: string) => ['ask', 'verified-answer', workspaceId] as const,
  preferences: ['ask', 'preferences'] as const,
  availability: (workspaceId: string) => ['ask', 'availability', workspaceId] as const,
  unanswered: (workspaceId: string) => ['ask', 'unanswered', workspaceId] as const,
}

/** The conversations changed (an answer was saved, one was deleted): so did what they prove. */
export function invalidateConversations(queryClient: QueryClient) {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: askKeys.conversations }),
    queryClient.invalidateQueries({ queryKey: ['ask', 'verified-answer'] }),
  ])
}

// The list endpoint returns at most 100 at a time: enough for the side column;
// its search and its workspace filter are done by the server, over every conversation.
const CONVERSATIONS = 100

/** The person's conversations; of one workspace when `workspaceId` is given. */
export function useConversations(search = '', workspaceId?: string) {
  const q = search.trim()
  return useQuery({
    queryKey: [...askKeys.conversations, { q, workspaceId: workspaceId ?? null }],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/ask/conversations', {
          params: {
            query: {
              limit: CONVERSATIONS,
              ...(q ? { q } : {}),
              ...(workspaceId ? { workspace_id: workspaceId } : {}),
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  })
}

export function getConversation(id: string, signal?: AbortSignal) {
  return unwrap(
    api.GET('/api/v1/ask/conversations/{conversation_id}', {
      params: { path: { conversation_id: id } },
      signal,
    }),
  )
}

export function useConversation(id: string | undefined) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: askKeys.conversation(id ?? ''),
    queryFn: async ({ signal }) =>
      withPeople(
        await getConversation(id!, signal),
        queryClient.getQueryData<ConversationDetail>(askKeys.conversation(id!)),
      ),
    enabled: Boolean(id),
    retry: false,
  })
}

/**
 * The people an answer named stay with the page that asked until it is loaded again: the
 * server does not keep them.
 */
export function withPeople(
  fresh: ConversationDetail,
  shown: ConversationDetail | undefined,
): ConversationDetail {
  const named = new Map(shown?.turns.map((turn) => [turn.id, turn.people]))
  return {
    ...fresh,
    turns: fresh.turns.map((turn) =>
      turn.outcome === 'people' ? { ...turn, people: named.get(turn.id) ?? null } : turn,
    ),
  }
}

export function useRenameConversation() {
  const queryClient = useQueryClient()
  const notify = useToast()
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      unwrap(
        api.PATCH('/api/v1/ask/conversations/{conversation_id}', {
          params: { path: { conversation_id: id } },
          body: { title },
        }),
      ),
    onMutate: ({ id, title }) => {
      queryClient.setQueriesData<Schemas['AskConversationPage']>(
        { queryKey: askKeys.conversations },
        (page) =>
          page
            ? {
                ...page,
                items: page.items.map((item) => (item.id === id ? { ...item, title } : item)),
              }
            : page,
      )
    },
    onSuccess: (conversation) => {
      queryClient.setQueryData<ConversationDetail>(
        askKeys.conversation(conversation.id),
        (detail) => (detail ? { ...detail, title: conversation.title } : detail),
      )
    },
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
    onSettled: (_data, _error, { id }) => {
      void queryClient.invalidateQueries({ queryKey: askKeys.conversations })
      void queryClient.invalidateQueries({ queryKey: askKeys.conversation(id) })
    },
  })
}

export function deleteConversation(id: string) {
  return unwrap(
    api.DELETE('/api/v1/ask/conversations/{conversation_id}', {
      params: { path: { conversation_id: id } },
    }),
  )
}

export function useFeedback(conversationId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      turnId,
      vote,
      reason,
    }: {
      turnId: string
      vote: Vote | null
      reason?: string
    }) =>
      unwrap(
        api.PUT('/api/v1/ask/conversations/{conversation_id}/turns/{turn_id}/feedback', {
          params: { path: { conversation_id: conversationId, turn_id: turnId } },
          body: { vote, reason: reason || null },
        }),
      ),
    // The vote shows at once; the server's answer confirms it.
    onMutate: ({ turnId, vote }) => {
      queryClient.setQueryData<ConversationDetail>(
        askKeys.conversation(conversationId),
        (detail) =>
          detail
            ? {
                ...detail,
                turns: detail.turns.map((turn) =>
                  turn.id === turnId ? { ...turn, feedback: vote } : turn,
                ),
              }
            : detail,
      )
    },
    onError: () =>
      void queryClient.invalidateQueries({ queryKey: askKeys.conversation(conversationId) }),
  })
}

/** Puts a proposal where its conversation is cached: replaced, or added to its turn. */
export function storeProposal(
  queryClient: ReturnType<typeof useQueryClient>,
  proposal: AskProposal,
) {
  void queryClient.invalidateQueries({ queryKey: askKeys.conversations })
  queryClient.setQueryData<ConversationDetail>(
    askKeys.conversation(proposal.conversation_id),
    (detail) =>
      detail
        ? {
            ...detail,
            turns: detail.turns.map((turn) => {
              if (turn.id !== proposal.turn_id) return turn
              const known = turn.proposals.some((item) => item.id === proposal.id)
              return {
                ...turn,
                proposals: known
                  ? turn.proposals.map((item) => (item.id === proposal.id ? proposal : item))
                  : [...turn.proposals, proposal],
              }
            }),
          }
        : detail,
  )
}

/** A change was written or taken back: the tables it may be in are read again. */
function storeWritten(queryClient: QueryClient, proposal: AskProposal) {
  storeProposal(queryClient, proposal)
  if (/row|view/.test(proposal.tool)) {
    void queryClient.invalidateQueries({ queryKey: ['databases'] })
  }
}

/** Confirms a proposal, with the changes the person made to it. */
export function useApplyProposal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ proposal, edits }: { proposal: AskProposal; edits: ProposalEdits | null }) =>
      unwrap(
        api.POST('/api/v1/ask/conversations/{conversation_id}/proposals/{proposal_id}/apply', {
          params: {
            path: { conversation_id: proposal.conversation_id, proposal_id: proposal.id },
          },
          body: { edits },
        }),
      ),
    onSuccess: (proposal) => storeWritten(queryClient, proposal),
  })
}

/** Takes an applied change back. */
export function useUndoProposal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (proposal: AskProposal) =>
      unwrap(
        api.POST('/api/v1/ask/conversations/{conversation_id}/proposals/{proposal_id}/undo', {
          params: {
            path: { conversation_id: proposal.conversation_id, proposal_id: proposal.id },
          },
        }),
      ),
    onSuccess: (proposal) => storeWritten(queryClient, proposal),
  })
}

/** Whether questions here can be answered with tools: what a database needs to be asked. */
export function useAskAvailability(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: askKeys.availability(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/ask/availability', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  })
}

/** Drops a proposal: nothing is written. */
export function useDiscardProposal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (proposal: AskProposal) =>
      unwrap(
        api.POST('/api/v1/ask/conversations/{conversation_id}/proposals/{proposal_id}/discard', {
          params: {
            path: { conversation_id: proposal.conversation_id, proposal_id: proposal.id },
          },
        }),
      ),
    onSuccess: (proposal) => storeProposal(queryClient, proposal),
  })
}

/** Turns a saved answer into a proposal: a page, a task or a fact, confirmed like the others. */
export function useAnswerAction(conversationId: string, turnId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (action: AnswerAction) =>
      unwrap(
        api.POST('/api/v1/ask/conversations/{conversation_id}/turns/{turn_id}/actions', {
          params: { path: { conversation_id: conversationId, turn_id: turnId } },
          body: action,
        }),
      ),
    onSuccess: (proposal) => storeProposal(queryClient, proposal),
  })
}

export function usePreferences() {
  return useQuery({
    queryKey: askKeys.preferences,
    queryFn: () => unwrap(api.GET('/api/v1/ask/preferences')),
    staleTime: 60_000,
  })
}

export function useSetPreferences() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (logQuestions: boolean) =>
      unwrap(api.PUT('/api/v1/ask/preferences', { body: { log_questions: logQuestions } })),
    onSuccess: (preferences) => queryClient.setQueryData(askKeys.preferences, preferences),
  })
}

export function useClaimIntro() {
  return useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/ask/intro')),
  })
}

export interface UnansweredFilters {
  projectId?: string
  status: UnansweredStatus
}

export function useUnanswered(workspaceId: string, filters: UnansweredFilters, enabled = true) {
  return useQuery({
    queryKey: [...askKeys.unanswered(workspaceId), filters],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/ask/unanswered', {
          params: {
            path: { workspace_id: workspaceId },
            query: { project_id: filters.projectId, status: filters.status, limit: 100 },
          },
        }),
      ),
    enabled,
    retry: false,
  })
}

export function useReviewUnanswered(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      id,
      status,
      pageId,
    }: {
      id: string
      status: UnansweredStatus
      pageId?: string | null
    }) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/ask/unanswered/{entry_id}', {
          params: { path: { workspace_id: workspaceId, entry_id: id } },
          body: { status, page_id: pageId ?? null },
        }),
      ),
    onSettled: () =>
      void queryClient.invalidateQueries({ queryKey: askKeys.unanswered(workspaceId) }),
  })
}

/** Pages of a workspace whose title starts with what is typed, for the page picker. */
export function usePageSuggestions(workspaceId: string, text: string) {
  const q = text.trim()
  return useQuery({
    queryKey: ['ask', 'page-picker', workspaceId, q],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/search/suggest', {
          params: { query: { q, workspace_id: [workspaceId], kind: ['page'], limit: 8 } },
        }),
      ),
    enabled: q.length > 0,
    staleTime: 30_000,
    placeholderData: (previous) => previous,
  })
}
