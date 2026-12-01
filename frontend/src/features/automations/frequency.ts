import type { Conditions, RuleCreate } from './api'
import { MODEL_ACTIONS } from './api'
import { EMPTY_CONDITIONS } from './draft'
import type { Schedule } from './schedule'
import { intervalMinutes, scheduleRate } from './schedule'
import type { SentenceContext } from './sentence'
import { onlyImported, scheduleText, triggerText } from './sentence'

export type FrequencyDraft = Pick<RuleCreate, 'trigger' | 'action' | 'conditions' | 'project_id'>

type MemoryTrigger = Extract<FrequencyDraft['trigger'], { type: 'memory_item' }>
type Cadence =
  | { kind: 'schedule'; schedule: Schedule; perDay: number; perWeek: number }
  | { kind: 'event'; event: 'manual' }
  | { kind: 'event'; event: 'page'; pageId?: string | null }
  | { kind: 'event'; event: 'message'; channelId?: string }
  | { kind: 'event'; event: 'import'; projectIds: string[] }
  | {
      kind: 'event'
      event: 'item'
      trigger: MemoryTrigger
      conditions: Conditions
      projectIds: string[]
    }
  | {
      kind: 'event'
      event: 'row_created' | 'property_changed' | 'date_reached' | 'button_clicked'
      databaseId?: string
    }

type Delivery =
  { type: 'channel'; id?: string | null } | { type: 'email' | 'notification' | 'webhook' }
type Frequency = Cadence & {
  costly: boolean
  publicFacing: boolean
  deliveries: Delivery[]
  high: boolean
}

function messageSources(conditions: FrequencyDraft['conditions']): boolean {
  return (
    conditions?.source_types?.length === 1 &&
    conditions.source_types[0] === 'messaging' &&
    !conditions.exclude_source_types?.includes('messaging')
  )
}

/** Mirrored conversation items use the conversation id as their connection id. */
export function messageTriggerChannelId(rule: Pick<FrequencyDraft, 'trigger' | 'conditions'>) {
  const ids = rule.conditions?.connection_ids
  return rule.trigger.type === 'memory_item' && messageSources(rule.conditions) && ids?.length === 1
    ? ids[0]
    : undefined
}

function cadenceOf(draft: FrequencyDraft): Cadence {
  const { trigger, action } = draft
  switch (trigger.type) {
    case 'schedule':
      return { kind: 'schedule', schedule: trigger, ...scheduleRate(trigger) }
    case 'memory_item': {
      const conditions = { ...EMPTY_CONDITIONS, ...draft.conditions }
      const projectIds = draft.project_id ? [draft.project_id] : conditions.project_ids
      if (messageSources(conditions)) {
        return { kind: 'event', event: 'message', channelId: messageTriggerChannelId(draft) }
      }
      const includedSources = conditions.source_types
      const imported =
        onlyImported(conditions) ||
        (includedSources.length > 0 && !includedSources.includes('manual'))
      const otherKinds = conditions.kinds.some((kind) => kind !== 'source')
      if (
        trigger.events?.length === 1 &&
        trigger.events[0] === 'created' &&
        imported &&
        !otherKinds
      ) {
        return { kind: 'event', event: 'import', projectIds }
      }
      return { kind: 'event', event: 'item', trigger, conditions, projectIds }
    }
    case 'page':
      return { kind: 'event', event: 'page', pageId: trigger.page_id }
    case 'manual':
      return { kind: 'event', event: 'manual' }
    case 'row_created':
    case 'property_changed':
    case 'date_reached':
    case 'button_clicked':
      return {
        kind: 'event',
        event: trigger.type,
        databaseId: action.type === 'database_action' ? action.database_id : undefined,
      }
  }
}

type OutboundAction =
  | FrequencyDraft['action']
  | NonNullable<Extract<FrequencyDraft['action'], { type: 'database_action' }>['steps']>[number]

function deliveryOf(action: OutboundAction): Delivery | undefined {
  switch (action.type) {
    case 'notify':
      return action.conversation_id
        ? { type: 'channel', id: action.conversation_id }
        : { type: 'notification' }
    case 'digest':
      return action.target === 'channel'
        ? { type: 'channel', id: action.conversation_id }
        : undefined
    case 'database_action':
      return action.operation === 'notify' ? { type: 'notification' } : undefined
    case 'connection_action':
      switch (action.action) {
        case 'post_message':
        case 'send_message':
          return { type: 'channel' }
        case 'send_email':
          return { type: 'email' }
        case 'send_notification':
          return { type: 'notification' }
        case 'send_webhook':
          return { type: 'webhook' }
      }
      return undefined
    case 'webhook':
      return { type: 'webhook' }
  }
}

export function frequencyOf(draft: FrequencyDraft): Frequency {
  const cadence = cadenceOf(draft)
  const { action } = draft
  const steps = action.type === 'database_action' ? (action.steps ?? []) : []
  const costly =
    MODEL_ACTIONS.includes(action.type) ||
    action.type === 'digest' ||
    steps.some((step) => step.type === 'fill_property')
  const deliveries = [action, ...steps].map(deliveryOf).filter((delivery) => delivery != null)
  const high =
    cadence.kind === 'schedule'
      ? cadence.perDay > 24
      : cadence.event !== 'manual' && cadence.event !== 'button_clicked'
  return { ...cadence, costly, publicFacing: deliveries.length > 0, deliveries, high }
}

function projectList(ids: string[], ctx: SentenceContext): string | undefined {
  const names = ids.map(ctx.projectName)
  if (names.length && names.every((name) => name !== undefined)) {
    return new Intl.ListFormat(ctx.language, { type: 'disjunction' }).format(names)
  }
}

export function frequencyText(frequency: Frequency, ctx: SentenceContext): string {
  const { t } = ctx
  if (frequency.kind === 'schedule') {
    const { schedule, perDay, perWeek } = frequency
    const when = scheduleText(schedule, ctx)
    if (schedule.every === 'daily') return t('frequency.daily', { when })
    if (schedule.every === 'weekly') return t('frequency.weekly', { when })
    return intervalMinutes(schedule) <= 1440
      ? t('frequency.intervalDay', { when, count: perDay })
      : t('frequency.intervalWeek', { when, count: perWeek })
  }
  switch (frequency.event) {
    case 'item': {
      const projects = projectList(frequency.projectIds, ctx)
      return t('frequency.item', {
        trigger: triggerText(frequency, ctx),
        projects,
        context: projects ? 'named' : undefined,
      })
    }
    case 'import': {
      const projects = projectList(frequency.projectIds, ctx)
      return t('frequency.import', { projects, context: projects ? 'named' : undefined })
    }
    case 'message': {
      const channel = frequency.channelId ? ctx.channelName(frequency.channelId) : undefined
      return t('frequency.message', { channel, context: channel ? 'named' : undefined })
    }
    case 'page': {
      const trigger = triggerText(
        { trigger: { type: 'page', page_id: frequency.pageId }, conditions: EMPTY_CONDITIONS },
        ctx,
      )
      return t('frequency.item', { trigger })
    }
    case 'manual':
      return t('frequency.manual')
    default: {
      const database = frequency.databaseId ? ctx.pageTitle(frequency.databaseId) : undefined
      return t(`frequency.${frequency.event}`, {
        database,
        context: database ? 'named' : undefined,
      })
    }
  }
}

export function frequencyWarning(frequency: Frequency, ctx: SentenceContext): string {
  if (!frequency.high) return ''
  const { t } = ctx
  const reasons = frequency.deliveries.map((delivery) => {
    if (delivery.type !== 'channel') return t(`frequency.warning.${delivery.type}`)
    const channel = delivery.id ? ctx.channelName(delivery.id) : undefined
    return t('frequency.warning.channel', { channel, context: channel ? 'named' : undefined })
  })
  if (frequency.costly) reasons.push(t('frequency.warning.model'))
  return [...new Set(reasons)].join(' ')
}
