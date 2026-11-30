/** Whether a question can be answered in agent mode, and what to ask the server for. */
import type { AskRequest, AskTurn } from './api'
import type { Scope } from './scope'

/**
 * Why agent mode cannot answer here: `disabled`, the instance admin turned it off; `scope`,
 * a question of every workspace; `model`, the workspace's chat model does not accept tools.
 * (Tokens never reach this screen: it is a browser session.)
 */
export type AgentUnavailable = 'disabled' | 'scope' | 'model'

/**
 * `chatTools` is what is known of the workspace's chat model: from its settings for an
 * admin, from the last answer otherwise; undefined while unknown, when the server decides.
 * `enabled` is the instance's `ask_agent_mode`.
 */
export function agentUnavailable(
  scope: Pick<Scope, 'kind'>,
  chatTools: boolean | undefined,
  enabled = true,
): AgentUnavailable | null {
  if (!enabled) return 'disabled'
  if (scope.kind === 'all') return 'scope'
  if (chatTools === false) return 'model'
  return null
}

/**
 * The mode of the request: sources only; agent mode (left to the server, which answers
 * in answer mode when agent mode is not available) while the switch is on; else answer.
 */
export function requestMode(
  sourcesOnly: boolean,
  agentOn: boolean,
  unavailable: AgentUnavailable | null,
): AskRequest['mode'] {
  if (sourcesOnly) return 'sources_only'
  return agentOn && !unavailable ? undefined : 'answer'
}

/**
 * What an answer tells of the chat model's tools: agent mode answered, or it was asked for
 * in one workspace or project and the answer came in answer mode (the model refused tools,
 * or does not accept them). Undefined when it says nothing.
 */
export function learnedTools(
  scope: Pick<Scope, 'kind'>,
  request: AskRequest,
  turn: AskTurn,
): boolean | undefined {
  if (scope.kind === 'all' || turn.outcome === 'no_model') return undefined
  // Switched off on the instance: it says nothing of the model.
  if (turn.notice === 'agent_disabled') return undefined
  if (turn.mode === 'agent') return true
  if (turn.notice === 'agent_unavailable') return false
  if (request.mode == null && turn.mode === 'answer') return false
  return undefined
}
