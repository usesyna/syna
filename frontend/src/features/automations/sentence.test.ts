import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { Action, Conditions, Trigger } from './api'
import { EMPTY_CONDITIONS, defaultAction, defaultTrigger } from './draft'
import en from './locales/en.json'
import italian from './locales/it.json'
import { describeRule, ruleName, segmentsOf, sentenceText } from './sentence'
import type { RuleShape, SentenceContext } from './sentence'

const LEVELS: Record<number, string> = { 0: 'Public', 10: 'Internal', 20: 'Restricted' }

function context(language: 'en' | 'it'): SentenceContext {
  return {
    t: i18n.getFixedT(language, 'automations'),
    language,
    projectName: (id) => ({ p1: 'Atlas', p2: 'Borealis' })[id],
    connectionName: (id) => (id === 'c1' ? 'Acme Jira' : undefined),
    levelName: (rank) => LEVELS[rank] ?? String(rank),
    personName: (id) => ({ u1: 'Ada', u2: 'Bob' })[id],
    pageTitle: (id) => (id === 'pg1' ? 'Roadmap' : undefined),
    channelName: (id) => (id === 'ch1' ? 'outages' : undefined),
    sourceName: (type) => ({ jira: 'Jira', github: 'GitHub', slack: 'Slack' })[type] ?? type,
  }
}

function rule(trigger: Trigger, action: Action, conditions: Partial<Conditions> = {}): RuleShape {
  return { trigger, action, conditions: { ...EMPTY_CONDITIONS, ...conditions } }
}

function say(shape: RuleShape, language: 'en' | 'it' = 'en'): string {
  return sentenceText(describeRule(shape, context(language)))
}

const memory = defaultTrigger('memory_item')

describe('the sentence of a rule', () => {
  it('says the default rules plainly in English', () => {
    expect(say(rule(memory, defaultAction('summarise'), { kinds: ['source'] }))).toBe(
      'When an item is added or changes, summarise it if it is longer than 1,500 characters.',
    )
    expect(
      say(
        rule(memory, defaultAction('extract_facts'), {
          kinds: ['source'],
          exclude_source_types: ['manual'],
        }),
      ),
    ).toBe(
      'When an imported item is added or changes, extract up to 8 facts from it if it is longer than 200 characters.',
    )
    expect(
      say(
        rule(
          { type: 'memory_item', events: ['created'], debounce_seconds: 30 },
          {
            type: 'classify',
            labels: ['decision', 'incident', 'bug', 'question', 'how-to'],
            multiple: false,
          },
          { kinds: ['source'] },
        ),
      ),
    ).toBe('When an item is added, label it as decision, incident, bug or 2 more.')
    expect(
      say(
        rule(
          {
            type: 'schedule',
            every: 'weekly',
            weekday: 'monday',
            time: '08:00',
            interval_minutes: null,
          },
          {
            ...(defaultAction('digest') as Extract<Action, { type: 'digest' }>),
            per_project: true,
          },
        ),
      ),
    ).toBe('Every Monday at 08:00, write what changed into a page “Weekly digest” in each project.')
  })

  it('says the default rules naturally in Italian', () => {
    expect(say(rule(memory, defaultAction('summarise'), { kinds: ['source'] }), 'it')).toBe(
      'Quando un elemento viene aggiunto o cambia, riassumilo se supera 1500 caratteri.',
    )
    expect(
      say(
        rule(
          {
            type: 'schedule',
            every: 'weekly',
            weekday: 'monday',
            time: '08:00',
            interval_minutes: null,
          },
          {
            ...(defaultAction('digest') as Extract<Action, { type: 'digest' }>),
            per_project: true,
          },
        ),
        'it',
      ),
    ).toBe(
      'Ogni lunedì alle 08:00, scrivi cosa è cambiato in una pagina «Weekly digest» in ogni progetto.',
    )
  })

  it('agrees in gender with pages in Italian', () => {
    const pages = rule(memory, defaultAction('summarise'), { kinds: ['page'] })
    expect(say(pages, 'it')).toBe(
      'Quando una pagina viene aggiunta o cambia, riassumila se supera 1500 caratteri.',
    )
    expect(
      say(
        rule(
          { type: 'page', page_id: 'pg1', debounce_seconds: 120 },
          { type: 'classify', labels: ['bug'], multiple: false },
        ),
        'it',
      ),
    ).toBe('Quando «Roadmap» cambia, etichettala come bug.')
    const batch = rule(
      { type: 'schedule', every: 'daily', time: '01:30', weekday: null, interval_minutes: null },
      defaultAction('summarise'),
      { kinds: ['page'] },
    )
    expect(say(batch, 'it')).toBe(
      "Ogni giorno all'01:30, prendi le pagine cambiate dall'ultima esecuzione e riassumi quelle che superano 1500 caratteri.",
    )
  })

  it('joins the conditions after the trigger', () => {
    const shape = rule(
      memory,
      { type: 'notify', user_ids: ['u1', 'u2'], conversation_id: null },
      {
        kinds: ['source'],
        project_ids: ['p1'],
        source_types: ['jira', 'github'],
        max_level_rank: 10,
        text_contains: 'refund',
      },
    )
    expect(say(shape)).toBe(
      'When an item is added or changes and it is in Atlas, comes from Jira or GitHub, is Internal or lower, and mentions “refund”, notify Ada and Bob.',
    )
    expect(say(shape, 'it')).toBe(
      'Quando un elemento viene aggiunto o cambia ed è in Atlas, arriva da Jira o GitHub, è di livello Internal o inferiore e menziona «refund», avvisa Ada e Bob.',
    )
  })

  it('goes through what changed when it runs on a schedule', () => {
    const shape = rule(
      { type: 'schedule', every: 'interval', interval_minutes: 120, time: null, weekday: null },
      { type: 'classify', labels: ['bug', 'question'], multiple: true },
      { kinds: ['source'], labels: ['support'] },
    )
    expect(say(shape)).toBe(
      'Every 2 hours, take the items changed since the last run (labelled support) and label each one with whichever of bug and question fit.',
    )
    expect(say(shape, 'it')).toBe(
      "Ogni 2 ore, prendi gli elementi cambiati dall'ultima esecuzione (con l'etichetta support) e assegna a ciascuno le etichette adatte tra bug e question.",
    )
  })

  it('marks the parts for the editor', () => {
    const segments = describeRule(rule(memory, defaultAction('summarise')), context('en'))
    expect(segments.map((segment) => segment.part)).toEqual([
      'text',
      'trigger',
      'text',
      'action',
      'text',
    ])
    expect(segmentsOf('<t>a</t> b <a>c</a>')).toEqual([
      { part: 'trigger', text: 'a' },
      { part: 'text', text: ' b ' },
      { part: 'action', text: 'c' },
    ])
  })

  it('says in which channel a rule posts', () => {
    const digest = rule(
      { type: 'manual' },
      {
        ...(defaultAction('digest') as Extract<Action, { type: 'digest' }>),
        target: 'channel',
        conversation_id: 'ch1',
      },
    )
    expect(say(digest)).toContain('post what changed in #outages.')
    expect(say(digest, 'it')).toContain('pubblica cosa è cambiato in #outages.')
    const hidden = rule(digest.trigger, { ...digest.action, conversation_id: 'ch9' } as Action)
    expect(say(hidden)).toContain("post what changed in a channel you can't open.")
    expect(say(hidden, 'it')).toContain(
      'pubblica cosa è cambiato in un canale che non puoi aprire.',
    )

    const both = rule(
      memory,
      { type: 'notify', user_ids: ['u1'], conversation_id: 'ch1' },
      { kinds: ['source'] },
    )
    expect(say(both)).toBe('When an item is added or changes, notify Ada and post it in #outages.')
    expect(say(both, 'it')).toBe(
      'Quando un elemento viene aggiunto o cambia, avvisa Ada e pubblicane il link in #outages.',
    )
    const channelOnly = rule(
      memory,
      { type: 'notify', user_ids: [], conversation_id: 'ch1' },
      { kinds: ['source'] },
    )
    expect(say(channelOnly)).toBe('When an item is added or changes, post it in #outages.')
    expect(say(channelOnly, 'it')).toBe(
      'Quando un elemento viene aggiunto o cambia, pubblicane il link in #outages.',
    )
  })

  it('names the webhook a rule sends to, when the reader may see it', () => {
    const action = { type: 'webhook' as const, webhook_id: 'w1', fields: [] }
    const named = {
      ...context('en'),
      webhookName: (id: string) => (id === 'w1' ? 'n8n' : undefined),
    }
    expect(sentenceText(describeRule(rule(memory, action), named))).toBe(
      'When anything is added or changes, send it to n8n.',
    )
    expect(say(rule(memory, action))).toBe(
      'When anything is added or changes, send it to a webhook.',
    )
  })

  it('translates the names of untouched default rules only', () => {
    const t = i18n.getFixedT('it', 'automations')
    expect(ruleName({ name: 'Classify by type', default_key: 'classify_by_type' }, t)).toBe(
      'Classifica per tipo',
    )
    expect(ruleName({ name: 'Sort support mail', default_key: 'classify_by_type' }, t)).toBe(
      'Sort support mail',
    )
  })
})

/** Every leaf path, with the placeholders of its text. */
function leaves(value: unknown, path = ''): Record<string, string[]> {
  if (typeof value === 'string')
    return { [path]: [...value.matchAll(/{{(\w+)}}/g)].map((m) => m[1]!).sort() }
  return Object.assign(
    {},
    ...Object.entries(value as Record<string, unknown>).map(([key, item]) =>
      leaves(item, path ? `${path}.${key}` : key),
    ),
  )
}

describe('the Italian strings', () => {
  it('cover every English one, with the same placeholders', () => {
    expect(leaves(italian)).toEqual(leaves(en))
  })
})
