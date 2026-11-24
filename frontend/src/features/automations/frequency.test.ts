import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { defaultAction, defaultTrigger } from './draft'
import type { FrequencyDraft } from './frequency'
import { frequencyOf, frequencyText, frequencyWarning } from './frequency'
import type { SentenceContext } from './sentence'

function context(language: 'en' | 'it' = 'en'): SentenceContext {
  return {
    t: i18n.getFixedT(language, 'automations'),
    language,
    projectName: (id) => (id === 'project' ? 'Homelab' : undefined),
    pageTitle: (id) => ({ database: 'Stack', page: 'Roadmap' })[id],
    channelName: (id) => (id === 'channel' ? 'updates' : undefined),
    connectionName: () => undefined,
    personName: () => undefined,
    levelName: String,
    sourceName: String,
  }
}

const model = defaultAction('summarise')
const memory = defaultTrigger('memory_item')

describe('automation frequency', () => {
  it.each([
    [15, 96, 672, true],
    [50, 29, 202, true],
    [60, 24, 168, false],
    [10080, 1, 1, false],
  ])('counts maximum runs for a %i-minute interval', (minutes, perDay, perWeek, high) => {
    expect(
      frequencyOf({
        trigger: { type: 'schedule', every: 'interval', interval_minutes: minutes },
        action: model,
      }),
    ).toMatchObject({ kind: 'schedule', perDay, perWeek, high, costly: true, publicFacing: false })
  })

  it('describes interval, daily and weekly schedules using the configured clock and weekday', () => {
    const interval = frequencyOf({
      trigger: { type: 'schedule', every: 'interval', interval_minutes: 15 },
      action: model,
    })
    expect(frequencyText(interval, context())).toBe('Every 15 minutes, up to 96 times a day.')
    expect(frequencyText(interval, context('it'))).toBe(
      'Ogni 15 minuti, fino a 96 volte al giorno.',
    )

    const daily = frequencyOf({
      trigger: { type: 'schedule', every: 'daily', time: '01:00' },
      action: model,
    })
    expect(daily).toMatchObject({ kind: 'schedule', perDay: 1, perWeek: 7, high: false })
    expect(frequencyText(daily, context('it'))).toBe("Ogni giorno all'01:00, una volta al giorno.")

    const weekly = frequencyOf({
      trigger: { type: 'schedule', every: 'weekly', weekday: 'friday', time: '09:00' },
      action: model,
    })
    expect(weekly).toMatchObject({ kind: 'schedule', perDay: 1, perWeek: 1, high: false })
    expect(frequencyText(weekly, context())).toBe('Every Friday at 09:00, once a week.')
  })

  it('describes imported items in the project scope or project condition', () => {
    const rule = {
      trigger: { type: 'memory_item', events: ['created'] },
      action: model,
      conditions: { kinds: ['source'], exclude_source_types: ['manual'] },
    } satisfies FrequencyDraft
    for (const scope of [
      { ...rule, project_id: 'project' },
      { ...rule, conditions: { ...rule.conditions, project_ids: ['project'] } },
    ]) {
      const frequency = frequencyOf(scope)
      expect(frequency).toMatchObject({ kind: 'event', event: 'import', high: true })
      expect(frequencyText(frequency, context())).toBe('For every item imported into Homelab.')
      expect(frequencyText(frequency, context('it'))).toBe(
        'Per ogni elemento importato in Homelab.',
      )
    }
    expect(frequencyText(frequencyOf({ ...rule, trigger: memory }), context())).toBe(
      'Each time an imported item is added or changes.',
    )
  })

  it('describes indexed conversation messages, using a channel name only when visible', () => {
    const frequency = frequencyOf({
      trigger: memory,
      conditions: { source_types: ['messaging'], connection_ids: ['channel'] },
      action: model,
    })
    expect(frequency).toMatchObject({ kind: 'event', event: 'message', high: true })
    expect(frequencyText(frequency, context())).toBe('As messages from #updates are indexed.')
    expect(frequencyText(frequency, { ...context(), channelName: () => undefined })).toBe(
      'As conversation messages are indexed.',
    )
  })

  it('describes page changes and keeps manual runs quiet', () => {
    const page = frequencyOf({ trigger: { type: 'page', page_id: 'page' }, action: model })
    expect(page).toMatchObject({ kind: 'event', event: 'page', high: true })
    expect(frequencyText(page, context())).toBe('Each time “Roadmap” changes.')
    const manual = frequencyOf({ trigger: { type: 'manual' }, action: model })
    expect(manual).toMatchObject({ kind: 'event', event: 'manual', high: false })
    expect(frequencyText(manual, context())).toBe('Only when someone runs it manually.')
    expect(frequencyWarning(manual, context())).toBe('')
  })

  it.each([
    [{ type: 'row_created' }, 'Each time a row is added to Stack.', true],
    [
      { type: 'property_changed', property: 'status' },
      'Each time the selected property of a row in Stack changes.',
      true,
    ],
    [
      { type: 'date_reached', property: 'due' },
      'For each row in Stack that reaches its scheduled date.',
      true,
    ],
    [
      { type: 'button_clicked', property: 'run' },
      'Only when someone clicks the row button in Stack.',
      false,
    ],
  ] satisfies [FrequencyDraft['trigger'], string, boolean][])(
    'describes a database trigger (%j) and detects model and notification steps',
    (trigger, description, high) => {
      const frequency = frequencyOf({
        trigger,
        action: {
          type: 'database_action',
          database_id: 'database',
          operation: 'steps',
          steps: [
            { type: 'fill_property', property: 'summary', instruction: 'Summarise the row' },
            { type: 'notify', conversation_id: 'channel' },
          ],
        },
      })
      expect(frequency).toMatchObject({ kind: 'event', high, costly: true, publicFacing: true })
      expect(frequencyText(frequency, context())).toBe(description)
      expect(frequencyWarning(frequency, context())).toBe(
        high ? 'Each run can post to #updates. Each run can call the model.' : '',
      )
    },
  )

  it.each([
    ['post_message', 'Each run can post to a channel.'],
    ['send_email', 'Each run can send an email.'],
    ['send_notification', 'Each run can send a notification.'],
    ['send_webhook', 'Each run can send a webhook request.'],
    ['create_draft_reply', ''],
  ])('recognizes outbound connector action %s', (action, reason) => {
    const frequency = frequencyOf({
      trigger: memory,
      action: {
        type: 'connection_action',
        action,
        connection_id: 'connector',
        inputs: { text: '{{item.summary}}' },
        model_text_inputs: ['text'],
      },
    })
    expect(frequency).toMatchObject({ publicFacing: Boolean(reason), costly: false })
    expect(frequencyWarning(frequency, context())).toBe(reason)
  })

  it('distinguishes a channel digest from a page digest', () => {
    const trigger = { type: 'schedule', every: 'interval', interval_minutes: 15 } as const
    const page = frequencyOf({ trigger, action: { type: 'digest', target: 'page' } })
    const channel = frequencyOf({
      trigger,
      action: { type: 'digest', target: 'channel', conversation_id: 'channel' },
    })
    expect(page).toMatchObject({ costly: true, publicFacing: false })
    expect(channel).toMatchObject({ costly: true, publicFacing: true })
  })
})
