import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useCreateRule, useUpdateRule } from '@/features/automations/api'
import type { Rule, RuleCreate } from '@/features/automations/api'
import type { Database } from '../model/types'

const WEEKDAYS = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
] as const
type Day = (typeof WEEKDAYS)[number]

export function isRecurringRow(rule: Rule) {
  return rule.action.type === 'database_action' && rule.action.operation === 'create_row'
}

/** A row that comes back every day or every week, from a template. */
export function RecurringRowEditor({
  workspace,
  database,
  rule,
  onClose,
}: {
  workspace: Workspace
  database: Database
  rule?: Rule
  onClose: () => void
}) {
  const { t } = useTranslation('databases')
  const { t: rules } = useTranslation('automations')
  const trigger = rule?.trigger.type === 'schedule' ? rule.trigger : null
  const action = rule?.action.type === 'database_action' ? rule.action : null
  const [day, setDay] = useState<Day | ''>(trigger ? (trigger.weekday ?? '') : 'monday')
  const [time, setTime] = useState(trigger?.time ?? '09:00')
  const [templateId, setTemplateId] = useState(
    action ? (action.template_id ?? '') : (database.templates[0]?.id ?? ''),
  )
  const [title, setTitle] = useState(action?.title ?? '')
  const [dateId, setDateId] = useState(action?.date_property ?? '')
  const [values, setValues] = useState(action?.values ?? {})
  const filled = database.properties.filter((prop) => prop.id in values)
  const create = useCreateRule(workspace.id)
  const update = useUpdateRule()
  const dates = database.properties.filter((prop) => prop.type === 'date')
  const template = database.templates.find((item) => item.id === templateId)
  const ready = Boolean(time && (template || title.trim()))

  function save() {
    if (!ready) return
    const body: Pick<RuleCreate, 'name' | 'trigger' | 'action'> = {
      name: t('recurring.name', { title: title.trim() || template?.name }).slice(0, 120),
      trigger: day
        ? { type: 'schedule', every: 'weekly', weekday: day, time }
        : { type: 'schedule', every: 'daily', time },
      action: {
        type: 'database_action',
        operation: 'create_row',
        database_id: database.id,
        template_id: templateId || null,
        title: title.trim() || null,
        date_property: dateId || null,
        values,
      },
    }
    if (rule) update.mutate({ ...body, ruleId: rule.id }, { onSuccess: onClose })
    else
      create.mutate(
        { ...body, project_id: database.project_id, enabled: true },
        { onSuccess: onClose },
      )
  }

  const issue = create.error ?? update.error
  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        save()
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <FormField label={t('recurring.when')}>
          <Select value={day} onChange={(event) => setDay(event.target.value as Day | '')}>
            <option value="">{t('recurring.daily')}</option>
            {WEEKDAYS.map((item) => (
              <option key={item} value={item}>
                {t('recurring.weekly', { day: rules(`weekdays.${item}`) })}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('recurring.time')}>
          <Input
            type="time"
            required
            value={time}
            onChange={(event) => setTime(event.target.value)}
          />
        </FormField>
        <FormField label={t('recurring.template')}>
          <Select value={templateId} onChange={(event) => setTemplateId(event.target.value)}>
            <option value="">{t('recurring.noTemplate')}</option>
            {database.templates.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('recurring.title')}>
          <Input
            value={title}
            maxLength={255}
            placeholder={template?.title || undefined}
            onChange={(event) => setTitle(event.target.value)}
          />
        </FormField>
        {dates.length > 0 ? (
          <FormField label={t('recurring.date')}>
            <Select value={dateId} onChange={(event) => setDateId(event.target.value)}>
              <option value="">{t('recurring.noDate')}</option>
              {dates.map((prop) => (
                <option key={prop.id} value={prop.id}>
                  {prop.name}
                </option>
              ))}
            </Select>
          </FormField>
        ) : null}
      </div>
      {filled.length > 0 ? (
        <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          {t('recurring.values', { names: filled.map((prop) => prop.name).join(', ') })}
          <Button size="xs" variant="ghost" onClick={() => setValues({})}>
            {t('recurring.clearValues')}
          </Button>
        </p>
      ) : null}
      {issue ? <FormAlert>{errorMessage(issue)}</FormAlert> : null}
      <div className="flex justify-end gap-2 border-t border-border pt-3">
        <Button size="sm" variant="ghost" onClick={onClose}>
          {t('cancel')}
        </Button>
        <Button
          type="submit"
          size="sm"
          variant="primary"
          disabled={!ready}
          loading={create.isPending || update.isPending}
        >
          {t('automation.save')}
        </Button>
      </div>
    </form>
  )
}
