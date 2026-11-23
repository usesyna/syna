import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Select } from '@/components/ui/Input'
import { useDatabaseContext } from '../context'
import { optionsOf } from '../model/types'

export function TaskSettings() {
  const { database, actions } = useDatabaseContext()
  const { t } = useTranslation('tasks')
  const [saving, setSaving] = useState(false)
  const people = database.properties.filter((p) => p.type === 'person')
  const settings = database.task_settings ?? {}
  const choices = database.properties.flatMap<{
    property: string
    option: string | null
    label: string
  }>((p) => {
    if (p.type === 'checkbox')
      return [{ property: p.id, option: null, label: t('checked', { name: p.name }) }]
    if (p.type !== 'status' && p.type !== 'select') return []
    return optionsOf(p).map((o) => ({
      property: p.id,
      option: o.id,
      label: p.name + ' / ' + o.name,
    }))
  })
  const selected = choices.findIndex(
    (c) => c.property === settings.done_property && c.option === (settings.done_option ?? null),
  )
  const assignee = settings.assigned_property ?? ''
  const missingPerson = !!assignee && !people.some((p) => p.id === assignee)
  const missingDone = !!settings.done_property && selected < 0
  async function save(person: string, choice: (typeof choices)[number] | undefined) {
    setSaving(true)
    try {
      await actions.update({
        task_settings: {
          assigned_property: person || null,
          done_property: choice?.property,
          done_option: choice?.option,
        },
      })
    } finally {
      setSaving(false)
    }
  }
  return (
    <fieldset disabled={saving} className="grid gap-2 border-t border-border pt-2">
      <legend className="text-xs font-semibold text-fg-muted">{t('settings')}</legend>
      <label className="grid gap-1 text-xs">
        {t('assigned')}
        <Select value={assignee} onChange={(e) => void save(e.target.value, choices[selected])}>
          {missingPerson && (
            <option value={assignee} disabled>
              {t('unavailable')}
            </option>
          )}
          <option value="">{t('anyPerson')}</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </label>
      <label className="grid gap-1 text-xs">
        {t('completion')}
        <Select
          value={missingDone ? -2 : selected}
          onChange={(e) =>
            void save(missingPerson ? '' : assignee, choices[Number(e.target.value)])
          }
        >
          {missingDone && (
            <option value={-2} disabled>
              {t('unavailable')}
            </option>
          )}
          <option value={-1}>{t('defaultStatus')}</option>
          {choices.map((c, index) => (
            <option key={index} value={index}>
              {c.label}
            </option>
          ))}
        </Select>
      </label>
    </fieldset>
  )
}
