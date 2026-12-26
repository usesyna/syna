/*
 * A rule being written in the editor: the same shape the API takes, with the
 * defaults of each trigger and action, the checks worth making before a round
 * trip, and the API's refusals placed next to the part they concern.
 */
import { ApiError } from '@/api/client'
import type { Schemas } from '@/api/client'
import type {
  Action,
  ActionType,
  Conditions,
  Rule,
  RuleCreate,
  RuleUpdate,
  Trigger,
  TriggerType,
} from './api'
import { EVENT_ONLY_ACTIONS } from './api'
import type { Part } from './sentence'

export interface Draft {
  name: string
  /** Null: the whole workspace. */
  project_id: string | null
  enabled: boolean
  trigger: Trigger
  conditions: Conditions
  action: Action
}

export const EMPTY_CONDITIONS: Conditions = {
  project_ids: [],
  kinds: [],
  source_types: [],
  exclude_source_types: [],
  connection_ids: [],
  min_level_rank: null,
  max_level_rank: null,
  labels: [],
  text_contains: null,
}

export function defaultTrigger(
  type: Extract<TriggerType, 'memory_item' | 'page' | 'schedule' | 'manual'>,
): Trigger {
  switch (type) {
    case 'memory_item':
      return { type, events: ['created', 'updated'], debounce_seconds: 30 }
    case 'page':
      return { type, page_id: null, debounce_seconds: 120 }
    case 'schedule':
      return { type, every: 'daily', time: '08:00', weekday: null, interval_minutes: null }
    case 'manual':
      return { type }
  }
}

/** The action types a person can pick in the editor: living blocks are made in their page. */
export const EDITABLE_ACTIONS = [
  'summarise',
  'extract_facts',
  'classify',
  'digest',
  'notify',
  'connection_action',
  'webhook',
] as const satisfies readonly ActionType[]

export function defaultAction(
  type: Exclude<ActionType, 'database_action'>,
  pageId?: string,
): Action {
  switch (type) {
    case 'summarise':
      return { type, min_chars: 1500, max_words: 60 }
    case 'extract_facts':
      return { type, min_chars: 200, max_facts: 8 }
    case 'classify':
      return { type, labels: [], multiple: false }
    case 'digest':
      return {
        type,
        rows: null,
        target: 'page',
        page_id: null,
        conversation_id: null,
        per_project: false,
        title: 'Weekly digest',
        max_items: 40,
        approval: null,
      }
    case 'notify':
      return { type, user_ids: [], conversation_id: null }
    case 'connection_action':
      return { type, connection_id: '', action: '', inputs: {}, model_text_inputs: [] }
    case 'living_block':
      return {
        type,
        page_id: pageId ?? '',
        instruction: '',
        project_ids: [],
        max_statements: 8,
        shape: 'auto',
      }
    case 'webhook':
      return { type, webhook_id: '', fields: ['title'] }
  }
}

export function newDraft(projectId: string | null): Draft {
  return {
    name: '',
    project_id: projectId,
    enabled: true,
    trigger: defaultTrigger('memory_item'),
    conditions: { ...EMPTY_CONDITIONS, kinds: ['source'] },
    action: defaultAction('classify'),
  }
}

export function draftOf(rule: Rule): Draft {
  return {
    name: rule.name,
    project_id: rule.project_id,
    enabled: rule.enabled,
    trigger: rule.trigger,
    conditions: { ...EMPTY_CONDITIONS, ...rule.conditions },
    action: rule.action,
  }
}

export function toCreate(draft: Draft, name: string): RuleCreate {
  return {
    name,
    project_id: draft.project_id,
    enabled: draft.enabled,
    trigger: draft.trigger,
    conditions: cleanConditions(draft.conditions),
    action: draft.action,
  }
}

/**
 * What saving the draft changes in the rule it was made from. A living block is changed from
 * other places too (its page, an agent): only the parts changed here are sent, and the server
 * keeps the others as they are now.
 */
export function behaviourChanges(draft: Draft, from: Rule): Partial<RuleUpdate> {
  const was = draftOf(from)
  const { trigger, action } = draft
  const conditions = cleanConditions(draft.conditions)
  if (action.type !== 'living_block' || was.action.type !== 'living_block') {
    return { trigger, conditions, action }
  }
  const before = was.action
  const differs = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b)
  const parts = (['instruction', 'project_ids', 'max_statements', 'shape'] as const).filter((key) =>
    differs(action[key], before[key]),
  )
  return {
    ...(differs(trigger, was.trigger) ? { trigger } : {}),
    ...(differs(conditions, cleanConditions(was.conditions)) ? { conditions } : {}),
    ...(parts.length
      ? { living_block: Object.fromEntries(parts.map((key) => [key, action[key]])) }
      : {}),
  }
}

/** What the API takes to try a rule or list its matches without saving it. */
export function draftBody(draft: Draft): Schemas['AutomationRuleDraft'] {
  return {
    project_id: draft.project_id,
    trigger: draft.trigger,
    conditions: cleanConditions(draft.conditions),
    action: draft.action,
  } as unknown as Schemas['AutomationRuleDraft']
}

export function cleanConditions(conditions: Conditions): Conditions {
  const text = conditions.text_contains?.trim()
  return { ...conditions, text_contains: text ? text : null }
}

/** Whether what the rule does changed: saving it then makes the editor its owner. */
export function behaviourChanged(draft: Draft, rule: Rule): boolean {
  const pick = (value: Pick<Draft, 'trigger' | 'conditions' | 'action'>) =>
    JSON.stringify([value.trigger, cleanConditions(value.conditions), value.action])
  return pick(draft) !== pick(draftOf(rule))
}

/** A problem with one part, as a key of the `editor.problems` strings. */
export interface Problem {
  part: Part | 'name' | 'general'
  key: string
  detail?: string
}

/** What can be told before asking the server. */
export function checkDraft(draft: Draft): Problem[] {
  const problems: Problem[] = []
  const { action, trigger, conditions } = draft
  if (EVENT_ONLY_ACTIONS.includes(action.type) && !['memory_item', 'page'].includes(trigger.type)) {
    problems.push({ part: 'trigger', key: 'eventOnly' })
  }
  if (
    trigger.type === 'schedule' &&
    trigger.every === 'interval' &&
    (!trigger.interval_minutes || trigger.interval_minutes < 15)
  ) {
    problems.push({ part: 'trigger', key: 'interval' })
  }
  if (
    conditions.min_level_rank != null &&
    conditions.max_level_rank != null &&
    conditions.min_level_rank > conditions.max_level_rank
  ) {
    problems.push({ part: 'conditions', key: 'levelOrder' })
  }
  if (action.type === 'classify') {
    if (action.labels.length === 0) problems.push({ part: 'action', key: 'labelsRequired' })
    const folded = action.labels.map((label) => label.trim().toLocaleLowerCase())
    if (new Set(folded).size !== folded.length) {
      problems.push({ part: 'action', key: 'labelsDistinct' })
    }
    if (folded.includes('none')) problems.push({ part: 'action', key: 'labelNone' })
  }
  if (action.type === 'digest' && action.target === 'channel' && !action.conversation_id) {
    problems.push({ part: 'action', key: 'channelRequired' })
  }
  if (
    action.type === 'digest' &&
    action.approval &&
    (action.per_project || (action.target === 'page' && !action.page_id))
  ) {
    problems.push({ part: 'action', key: 'approvalDestination' })
  }
  if (action.type === 'notify' && action.user_ids.length === 0 && !action.conversation_id) {
    problems.push({ part: 'action', key: 'peopleRequired' })
  }
  if (action.type === 'connection_action' && (!action.connection_id || !action.action)) {
    problems.push({ part: 'action', key: 'connectionRequired' })
  }
  if (action.type === 'webhook' && !action.webhook_id) {
    problems.push({ part: 'action', key: 'webhookRequired' })
  }
  return problems
}

const CODE_PARTS: Record<string, Problem['part']> = {
  'automation_rule.unknown_project': 'conditions',
  'automation_rule.digest_page': 'action',
  'automation_rule.unknown_recipient': 'action',
  'automation_rule.unknown_connection': 'action',
  'automation_rule.unknown_action': 'action',
  'automation_rule.unknown_webhook': 'action',
  'project.not_found': 'general',
}

const DETAIL_PARTS: [RegExp, Problem['part']][] = [
  [/label|'none'/i, 'action'],
  [/notification|connection action|react to/i, 'trigger'],
  [/level_rank/i, 'conditions'],
  [/schedule|interval|weekday|HH:MM/i, 'trigger'],
  [/input|template|model_text/i, 'action'],
]

/** Refusals of the channel a rule posts in, by code and reason, as `editor.problems` keys. */
const CHANNEL_PROBLEMS: Record<string, string> = {
  'automation_rule.channel_audience:guest': 'channelGuest',
  'automation_rule.channel_audience:project': 'channelProject',
  'automation_rule.channel_audience:level': 'channelLevel',
  'automation_rule.channel_target': 'channelTarget',
  'conversation.not_found': 'channelMissing',
  'automation_rule.unknown_approver': 'approverMember',
  'automation_rule.approver_access': 'approverAccess',
  'automation_rule.webhook_scope:project': 'webhookProject',
  'automation_rule.webhook_scope:level': 'webhookLevel',
}

/** Which part a refusal of the server is about, with its words. */
export function problemOf(error: unknown): Problem {
  if (!(error instanceof ApiError)) return { part: 'general', key: 'server' }
  const detail = error.detail ?? undefined
  const reason = typeof error.params.reason === 'string' ? `:${error.params.reason}` : ''
  const channel = CHANNEL_PROBLEMS[`${error.code}${reason}`] ?? CHANNEL_PROBLEMS[error.code ?? '']
  if (channel) return { part: 'action', key: channel }
  if (error.code && CODE_PARTS[error.code]) {
    return { part: CODE_PARTS[error.code]!, key: 'server', detail }
  }
  if (error.code === 'request.invalid') {
    const errors = (error.params.errors as { loc?: unknown[]; message?: string }[]) ?? []
    const first = errors[0]
    const field = first?.loc?.[1]
    const part: Problem['part'] =
      field === 'trigger' || field === 'conditions' || field === 'action' || field === 'name'
        ? field
        : 'general'
    return { part, key: 'server', detail: first?.message ?? detail }
  }
  if (error.code === 'automation_rule.invalid' && detail) {
    const match = DETAIL_PARTS.find(([pattern]) => pattern.test(detail))
    return { part: match?.[1] ?? 'general', key: 'server', detail }
  }
  return { part: 'general', key: 'server', detail }
}
