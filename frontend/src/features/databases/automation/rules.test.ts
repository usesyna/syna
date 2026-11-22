import i18next from 'i18next'
import { describe, expect, it } from 'vitest'
import en from '../locales/en.json'
import itLocale from '../locales/it.json'
import type { Property } from '../model/types'
import { presets, stepText, triggerText } from './rules'

const status: Property = {
  id: 'status',
  name: 'Status',
  type: 'status',
  deleted_at: null,
  config: {
    options: [{ id: 'done', name: 'Done', color: 'green', group: 'complete' }],
  },
}
const completed: Property = {
  id: 'completed',
  name: 'Completed on',
  type: 'date',
  config: {},
  deleted_at: null,
}

describe('database automation sentences', () => {
  it('describes the status transition and a typed completion action in English and Italian', async () => {
    const i18n = i18next.createInstance()
    await i18n.init({
      lng: 'en',
      defaultNS: 'databases',
      resources: { en: { databases: en }, it: { databases: itLocale } },
    })
    const properties = [status, completed]
    const preset = presets(properties)[0]!
    const english = i18n.getFixedT('en', 'databases')
    const italian = i18n.getFixedT('it', 'databases')
    expect(triggerText(preset.trigger, properties, english)).toBe('Status becomes Done')
    expect(stepText(preset.step, properties, english)).toBe('set Completed on to today')
    expect(triggerText(preset.trigger, properties, italian)).toBe('Status diventa Done')
    expect(stepText(preset.step, properties, italian)).toBe('imposta Completed on a oggi')
    expect(
      triggerText(
        { type: 'property_changed', property: 'status', match_empty_to: true },
        properties,
        english,
      ),
    ).toBe('Status becomes empty')
  })
})
