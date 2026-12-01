/*
 * What a rule does, said as one sentence in the language of the interface:
 * "When an item is added or changes, summarise it if it is longer than 1,500
 * characters." The sentence is a list of segments, so that the editor can turn
 * the trigger, the conditions and the action into buttons in place.
 *
 * The templates live in the locale files with <t>, <c> and <a> marking the
 * parts; Italian agreement (aggiunto / aggiunta, riassumilo / riassumila) goes
 * through the `female` context of i18next.
 */
import type { TFunction } from 'i18next'
import type { Action, Conditions, RuleCreate, Trigger } from './api'
import { isItemAction } from './api'
import { intervalMinutes } from './schedule'
import type { Schedule } from './schedule'

export type Part = 'trigger' | 'conditions' | 'action'
export interface Segment {
  part: Part | 'text'
  text: string
}

export interface RuleShape {
  trigger: Trigger
  conditions: Conditions
  action: Action
}

/** Names of what a rule refers to by id, as the reader may see them. */
export interface SentenceContext {
  t: TFunction<'automations'>
  language: string
  projectName: (id: string) => string | undefined
  connectionName: (id: string) => string | undefined
  /** The name of a webhook, which only admins can read. */
  webhookName?: (id: string) => string | undefined
  levelName: (rank: number) => string
  personName: (id: string) => string | undefined
  pageTitle: (id: string) => string | undefined
  /** The name of a channel, without its "#". */
  channelName: (id: string) => string | undefined
  sourceName: (sourceType: string) => string
}

/** How the rule meets the items it acts on. */
export type Mode = 'event' | 'batch' | 'scheduled'

export function modeOf(rule: Pick<RuleShape, 'trigger' | 'action'>): Mode {
  if (
    rule.trigger.type === 'memory_item' ||
    rule.trigger.type === 'page' ||
    rule.trigger.type === 'property_changed' ||
    rule.trigger.type === 'row_created' ||
    rule.trigger.type === 'button_clicked'
  )
    return 'event'
  return isItemAction(rule.action.type) ? 'batch' : 'scheduled'
}

/** Whether the conditions change anything for this rule. */
export function usesConditions(rule: Pick<RuleShape, 'trigger' | 'action'>): boolean {
  return modeOf(rule) !== 'scheduled'
}

const LONG_LIST = 4

function list(
  values: string[],
  ctx: SentenceContext,
  type: 'conjunction' | 'disjunction',
  more: 'labels' | 'people' | 'none' = 'none',
): string {
  if (values.length > LONG_LIST && more !== 'none') {
    const shown = values.slice(0, LONG_LIST - 1).join(', ')
    return ctx.t(`more.${more}.${type}`, { list: shown, count: values.length - LONG_LIST + 1 })
  }
  return new Intl.ListFormat(ctx.language, { type }).format(values)
}

/** Only imported items: notes written here are left out, nothing else is. */
export function onlyImported(conditions: Conditions): boolean {
  return conditions.exclude_source_types.includes('manual')
}

/** Italian agreement: the rule talks about pages only. */
function isFemale(rule: { trigger: RuleCreate['trigger']; conditions: Conditions }): boolean {
  if (rule.trigger.type === 'page') return true
  return rule.conditions.kinds.length > 0 && rule.conditions.kinds.every((kind) => kind === 'page')
}

type SubjectKey = 'anything' | 'source' | 'imported' | 'fact' | 'page'

function subjectKeys(conditions: Conditions): SubjectKey[] {
  const kinds = conditions.kinds.length ? conditions.kinds : []
  if (kinds.length === 0) return [onlyImported(conditions) ? 'imported' : 'anything']
  return kinds.map((kind) => (kind === 'source' && onlyImported(conditions) ? 'imported' : kind))
}

/** "an item", "a fact or a page": what an event is about. */
export function subject(conditions: Conditions, ctx: SentenceContext): string {
  return list(
    subjectKeys(conditions).map((key) => ctx.t(`subject.one.${key}`)),
    ctx,
    'disjunction',
  )
}

/** "the items", "the facts and the pages": what a batch goes through. */
function subjectPlural(conditions: Conditions, ctx: SentenceContext): string {
  return list(
    subjectKeys(conditions).map((key) => ctx.t(`subject.many.${key}`)),
    ctx,
    'conjunction',
  )
}

function clock(time: string | null | undefined): { time: string; context?: string } {
  const value = time ?? '00:00'
  // Italian: "all'una", "alle due".
  return { time: value, context: value.startsWith('01:') ? 'h1' : undefined }
}

/** The trigger in words, without the conditions. */
export function triggerText(
  rule: { trigger: RuleCreate['trigger']; conditions: Conditions },
  ctx: SentenceContext,
): string {
  const { t } = ctx
  const trigger = rule.trigger
  switch (trigger.type) {
    case 'property_changed':
      return t('database.propertyChanged')
    case 'row_created':
      return t('database.rowCreated')
    case 'date_reached':
      return t('database.dateReached')
    case 'button_clicked':
      return t('database.buttonClicked')
    case 'memory_item': {
      const events = trigger.events ?? ['created', 'updated']
      const key =
        events.includes('created') && events.includes('updated')
          ? 'both'
          : events.includes('created')
            ? 'created'
            : 'updated'
      return t(`trigger.memory.${key}`, {
        subject: subject(rule.conditions, ctx),
        context: isFemale(rule) ? 'female' : undefined,
      })
    }
    case 'page': {
      const title = trigger.page_id ? ctx.pageTitle(trigger.page_id) : undefined
      return title ? t('trigger.page.one', { page: title }) : t('trigger.page.any')
    }
    case 'schedule':
      return scheduleText(trigger, ctx)
    case 'manual':
      return t('trigger.manual')
  }
}

export function scheduleText(trigger: Schedule, ctx: Pick<SentenceContext, 't'>): string {
  const { t } = ctx
  if (trigger.every === 'interval') {
    const minutes = intervalMinutes(trigger)
    if (minutes % 1440 === 0) return t('trigger.everyDays', { count: minutes / 1440 })
    if (minutes % 60 === 0) return t('trigger.everyHours', { count: minutes / 60 })
    return t('trigger.everyMinutes', { count: minutes })
  }
  const at = clock(trigger.time)
  if (trigger.every === 'weekly') {
    return t('trigger.weekly', {
      day: t(`weekdays.${trigger.weekday ?? 'monday'}`),
      time: at.time,
      context: at.context,
    })
  }
  return t('trigger.daily', { time: at.time, context: at.context })
}

/** Each condition as a phrase: verbs after "it" for events, adjuncts for batches. */
export function conditionPhrases(
  conditions: Conditions,
  ctx: SentenceContext,
  form: 'event' | 'batch',
): string[] {
  const { t } = ctx
  type Key =
    | 'projects'
    | 'sources'
    | 'excluded'
    | 'connections'
    | 'levelAtMost'
    | 'levelAtLeast'
    | 'levelBetween'
    | 'levelIs'
    | 'labels'
    | 'text'
  const phrase = (
    key: Key,
    values: { list?: string; level?: string; min?: string; max?: string; text?: string },
  ) => t(`conditions.${form}.${key}`, values)
  const phrases: string[] = []
  if (conditions.project_ids.length) {
    const names = conditions.project_ids.map((id) => ctx.projectName(id) ?? t('unknown.project'))
    phrases.push(phrase('projects', { list: list(names, ctx, 'disjunction') }))
  }
  if (conditions.source_types.length) {
    const names = conditions.source_types.map(ctx.sourceName)
    phrases.push(phrase('sources', { list: list(names, ctx, 'disjunction') }))
  }
  const excluded = conditions.exclude_source_types.filter((type) => type !== 'manual')
  if (excluded.length) {
    phrases.push(
      phrase('excluded', { list: list(excluded.map(ctx.sourceName), ctx, 'disjunction') }),
    )
  }
  if (conditions.connection_ids.length) {
    const names = conditions.connection_ids.map(
      (id) => ctx.connectionName(id) ?? t('unknown.connection'),
    )
    phrases.push(phrase('connections', { list: list(names, ctx, 'disjunction') }))
  }
  const low = conditions.min_level_rank
  const high = conditions.max_level_rank
  if (low != null && high != null) {
    phrases.push(
      low === high
        ? phrase('levelIs', { level: ctx.levelName(low) })
        : phrase('levelBetween', { min: ctx.levelName(low), max: ctx.levelName(high) }),
    )
  } else if (high != null) {
    phrases.push(phrase('levelAtMost', { level: ctx.levelName(high) }))
  } else if (low != null) {
    phrases.push(phrase('levelAtLeast', { level: ctx.levelName(low) }))
  }
  if (conditions.labels.length) {
    phrases.push(phrase('labels', { list: list(conditions.labels, ctx, 'disjunction', 'labels') }))
  }
  if (conditions.text_contains?.trim()) {
    phrases.push(phrase('text', { text: conditions.text_contains.trim() }))
  }
  return phrases
}

function labelList(action: Extract<Action, { type: 'classify' }>, ctx: SentenceContext): string {
  if (!action.labels.length) return ctx.t('placeholder.labels')
  return list(action.labels, ctx, action.multiple ? 'conjunction' : 'disjunction', 'labels')
}

/** The action in words, as it reads after the trigger. */
export function actionText(rule: RuleShape, ctx: SentenceContext): string {
  const { t } = ctx
  const action = rule.action
  const mode = modeOf(rule)
  const form = mode === 'batch' ? 'batch' : 'event'
  const context = isFemale(rule) ? 'female' : undefined
  switch (action.type) {
    case 'database_action':
      return t(`database.${action.operation}`)
    case 'summarise': {
      const chars = formatCount(action.min_chars ?? 1500, ctx.language)
      return (action.min_chars ?? 1500) > 0
        ? t(`action.summarise.${form}`, { chars, context })
        : t(`action.summarise.${form}Always`, { context })
    }
    case 'extract_facts': {
      const chars = formatCount(action.min_chars ?? 200, ctx.language)
      const count = action.max_facts ?? 8
      return (action.min_chars ?? 200) > 0
        ? t(`action.extract.${form}`, { chars, count, context })
        : t(`action.extract.${form}Always`, { count, context })
    }
    case 'classify':
      return t(`action.classify.${form}${action.multiple ? 'Many' : 'One'}`, {
        labels: labelList(action, ctx),
        context,
      })
    case 'notify': {
      const names = action.user_ids.map((id) => ctx.personName(id) ?? t('unknown.person'))
      const people = names.length
        ? list(names, ctx, 'conjunction', 'people')
        : t('placeholder.people')
      if (!action.conversation_id) return t('action.notify', { people })
      const channel = ctx.channelName(action.conversation_id)
      const where = channel ? t('action.inChannel', { channel }) : t('unknown.channel')
      return names.length
        ? t('action.notifyAndPost', { people, where })
        : t('action.post', { where })
    }
    case 'webhook':
      if (!action.webhook_id) return t('placeholder.webhook')
      return t('action.webhook', {
        webhook: ctx.webhookName?.(action.webhook_id) ?? t('unknown.webhook'),
        context,
      })
    case 'connection_action':
      if (!action.connection_id || !action.action) return t('placeholder.connection')
      return t('action.connection', {
        action: action.action,
        connection: ctx.connectionName(action.connection_id) ?? t('unknown.connection'),
      })
    case 'digest': {
      const title = action.title ?? ''
      if (action.target === 'channel') {
        const channel = action.conversation_id ? ctx.channelName(action.conversation_id) : undefined
        return t('action.digest.channel', {
          where: channel ? t('action.inChannel', { channel }) : t('unknown.channel'),
        })
      }
      if (action.per_project) return t('action.digest.perProject', { title })
      const page = action.page_id ? ctx.pageTitle(action.page_id) : undefined
      if (page) return t('action.digest.page', { page })
      if (action.page_id) return t('action.digest.somePage')
      return t('action.digest.newPage', { title })
    }
    case 'living_block': {
      const page = ctx.pageTitle(action.page_id)
      return page
        ? t('action.living.page', { page, instruction: action.instruction })
        : t('action.living.thisPage', { instruction: action.instruction })
    }
  }
}

function formatCount(value: number, language: string): string {
  return new Intl.NumberFormat(language).format(value)
}

const TAG = /<([tca])>(.*?)<\/\1>/g
const PARTS: Record<string, Part> = { t: 'trigger', c: 'conditions', a: 'action' }

/** Splits a template such as "When <t>x</t>, <a>y</a>." into segments. */
export function segmentsOf(template: string): Segment[] {
  const segments: Segment[] = []
  let last = 0
  for (const match of template.matchAll(TAG)) {
    if (match.index > last) segments.push({ part: 'text', text: template.slice(last, match.index) })
    segments.push({ part: PARTS[match[1]!]!, text: match[2]! })
    last = match.index + match[0].length
  }
  if (last < template.length) segments.push({ part: 'text', text: template.slice(last) })
  return segments
}

/** The whole rule as segments: plain words and the three parts. */
export function describeRule(rule: RuleShape, ctx: SentenceContext): Segment[] {
  const { t } = ctx
  const mode = modeOf(rule)
  const trigger = triggerText(rule, ctx)
  const action = actionText(rule, ctx)
  const context = isFemale(rule) ? 'female' : undefined
  if (mode === 'scheduled') {
    return segmentsOf(t('sentence.scheduled', { trigger, action }))
  }
  const phrases = conditionPhrases(rule.conditions, ctx, mode)
  if (mode === 'batch') {
    const items = subjectPlural(rule.conditions, ctx)
    if (!phrases.length) return segmentsOf(t('sentence.batch', { trigger, items, action, context }))
    const conditions = new Intl.ListFormat(ctx.language, { type: 'unit' }).format(phrases)
    return segmentsOf(
      t('sentence.batchWithConditions', { trigger, items, conditions, action, context }),
    )
  }
  if (!phrases.length) return segmentsOf(t('sentence.event', { trigger, action }))
  const conditions = new Intl.ListFormat(ctx.language, { type: 'conjunction' }).format(phrases)
  return segmentsOf(
    t('sentence.eventWithConditions', {
      trigger,
      conditions,
      action,
      // Italian: "ed è", not "e è".
      context: /^[eèé]/i.test(conditions) ? 'vowel' : undefined,
    }),
  )
}

export function sentenceText(segments: Segment[]): string {
  return segments.map((segment) => segment.text).join('')
}

// --- Default rules --------------------------------------------------------------

/** The names the API gives the default rules; untouched names are shown translated. */
const DEFAULT_NAMES: Record<string, string> = {
  summarise_long_items: 'Summarise long items',
  extract_facts: 'Extract facts from imported items',
  classify_by_type: 'Classify by type',
  weekly_digest: 'Weekly digest per project',
}

export const DEFAULT_KEYS = Object.keys(DEFAULT_NAMES)

export function ruleName(
  rule: { name: string; default_key?: string | null },
  t: TFunction<'automations'>,
): string {
  const key = rule.default_key
  if (key && DEFAULT_NAMES[key] === rule.name)
    return t(`defaults.${key}` as 'defaults.extract_facts')
  return rule.name
}
