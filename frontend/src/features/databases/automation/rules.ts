import type { TFunction } from 'i18next'
import type { Schemas } from '@/api/client'
import type { Rule } from '@/features/automations/api'
import { isEditable, optionsOf } from '../model/types'
import type { FilterNode, Property } from '../model/types'

export type Trigger = Schemas['AutomationRuleCreate']['trigger']
export type RowActionDraft = Schemas['RuleDatabaseAction']
export type RowStep = NonNullable<RowActionDraft['steps']>[number]
export type RowValue = Schemas['RowValue']
export type PreviewRow = Schemas['AutomationRowPreview']

export const triggers = [
  'row_created',
  'property_changed',
  'date_reached',
  'button_clicked',
] as const
export const stepTypes = [
  'set_properties',
  'create_row',
  'duplicate_row',
  'notify',
  'fill_property',
  'connection_action',
  'webhook',
] as const

export function writableProperties(properties: Property[]) {
  return properties.filter(
    (prop) => isEditable(prop) && !['files', 'relation', 'page', 'mention'].includes(prop.type),
  )
}

/** What a webhook step may send of a row: plain values, never people or references. */
export function webhookProperties(properties: Property[]) {
  return writableProperties(properties).filter((prop) => prop.type !== 'person')
}

export function triggerProperties(type: Trigger['type'], props: Property[]) {
  if (type === 'date_reached') return props.filter((prop) => prop.type === 'date')
  if (type === 'button_clicked') return props.filter((prop) => prop.type === 'button')
  return writableProperties(props)
}

export function newTrigger(type: (typeof triggers)[number], properties: Property[]): Trigger {
  if (type === 'row_created') return { type }
  return { type, property: triggerProperties(type, properties)[0]?.id ?? '' }
}

export function newStep(type: RowStep['type'], properties: Property[]): RowStep {
  const writable = writableProperties(properties)
  switch (type) {
    case 'set_properties':
      return { type, values: [{ property: '', source: 'value', value: null }] }
    case 'create_row':
      return { type, target_database_id: '', relation_property: '', values: [] }
    case 'duplicate_row':
      return { type }
    case 'notify':
      return { type, user_ids: [], recipient_property: null }
    case 'fill_property':
      return {
        type,
        property: writable.find((prop) => prop.type === 'text')?.id ?? writable[0]?.id ?? '',
        instruction: '',
      }
    case 'connection_action':
      return { type, connection_id: '', action: '', inputs: {}, property_inputs: {} }
    case 'webhook':
      return { type, webhook_id: '', fields: ['title'], properties: [] }
  }
}

function propertyName(properties: Property[], id: string | undefined, t: TFunction<'databases'>) {
  return properties.find((prop) => prop.id === id)?.name ?? t('automation.property')
}

export function triggerText(trigger: Trigger, properties: Property[], t: TFunction<'databases'>) {
  switch (trigger.type) {
    case 'property_changed': {
      const prop = properties.find((prop) => prop.id === trigger.property)
      const property = propertyName(properties, trigger.property, t)
      const label = (value: unknown) =>
        optionsOf(prop).find((option) => option.id === value)?.name ?? String(value)
      const before = trigger.match_empty_from
        ? t('automation.emptyValue')
        : trigger.from_value != null
          ? label(trigger.from_value)
          : null
      const after = trigger.match_empty_to
        ? t('automation.emptyValue')
        : trigger.to != null
          ? label(trigger.to)
          : null
      if (before && after) return t('automation.transition', { property, before, after })
      if (before) return t('automation.leaves', { property, before })
      if (after) return t('automation.becomes', { property, after })
      return t('automation.changes', { property })
    }
    case 'row_created':
      return t('automation.trigger.row_created')
    case 'button_clicked':
      return t('automation.clicked', { property: propertyName(properties, trigger.property, t) })
    case 'date_reached': {
      const property = propertyName(properties, trigger.property, t)
      const offset = trigger.offset_days ?? 0
      if (trigger.overdue) return t('automation.overdueSentence', { property, count: offset })
      if (offset < 0) return t('automation.beforeDate', { property, count: -offset })
      if (offset > 0) return t('automation.afterDate', { property, count: offset })
      return t('automation.onDate', { property })
    }
    default:
      return t('automation.trigger.schedule')
  }
}

export function stepText(step: RowStep, properties: Property[], t: TFunction<'databases'>) {
  if (step.type === 'set_properties') {
    const value = step.values[0]
    if (!value || step.values.length > 1) {
      return t('automation.setMultiple', { count: step.values.length })
    }
    const property = propertyName(properties, value.property, t)
    const prop = properties.find((item) => item.id === value.property)
    const source = value.source ?? 'value'
    const assigned =
      source === 'property'
        ? propertyName(properties, String(value.value), t)
        : source === 'value'
          ? (optionsOf(prop).find(({ id }) => id === value.value)?.name ??
            (value.value == null
              ? t('automation.emptyValue')
              : typeof value.value === 'object'
                ? t('automation.source.value')
                : String(value.value)))
          : t(`automation.source.${source}`)
    return t('automation.setOne', { property, value: assigned })
  }
  if (step.type === 'fill_property') {
    return t('automation.fillOne', { property: propertyName(properties, step.property, t) })
  }
  if (
    step.type === 'notify' &&
    step.conversation_id &&
    !step.recipient_property &&
    !step.user_ids?.length
  ) {
    return t('automation.postChannel')
  }
  return t(`automation.step.${step.type}`)
}

export function adaptRule(
  rule: Rule,
): { trigger: Trigger; filter: FilterNode | null; steps: RowStep[] } | null {
  if (rule.action.type !== 'database_action') return null
  if (rule.action.operation === 'steps') {
    return {
      trigger: rule.trigger,
      filter: (rule.action.filter as FilterNode | null) ?? null,
      steps: rule.action.steps ?? [],
    }
  }
  const { recipient_property, date_property, offset_days, filters } = rule.action
  if (rule.action.operation !== 'notify' || !recipient_property) return null
  return {
    trigger: date_property
      ? { type: 'date_reached', property: date_property, offset_days }
      : rule.trigger,
    filter: filters.length ? { and: filters } : null,
    steps: [{ type: 'notify', recipient_property }],
  }
}

export function presets(properties: Property[]) {
  const person = properties.find((prop) => prop.type === 'person')
  const date = properties.find((prop) => prop.type === 'date')
  const completed = properties.find(
    (prop) => prop.type === 'date' && /^(completed on|completata il)$/i.test(prop.name),
  )
  const status = properties.find((prop) => prop.type === 'status')
  const done = optionsOf(status).find((option) => option.group === 'complete')
  const choices: {
    key: 'assignPreset' | 'duePreset' | 'completePreset'
    trigger: Trigger
    step: RowStep
  }[] = []
  if (person)
    choices.push({
      key: 'assignPreset',
      trigger: { type: 'row_created' },
      step: { type: 'set_properties', values: [{ property: person.id, source: 'creator' }] },
    })
  if (person && date)
    choices.push({
      key: 'duePreset',
      trigger: { type: 'date_reached', property: date.id, offset_days: -1 },
      step: { type: 'notify', recipient_property: person.id },
    })
  if (status && done && completed)
    choices.push({
      key: 'completePreset',
      trigger: { type: 'property_changed', property: status.id, to: done.id },
      step: { type: 'set_properties', values: [{ property: completed.id, source: 'today' }] },
    })
  return choices
}
