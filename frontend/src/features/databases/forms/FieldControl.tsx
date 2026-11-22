import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import type { Schemas } from '@/api/client'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Select, Textarea } from '@/components/ui/Input'
import { cn } from '@/lib/cn'

export type Field = Schemas['FormField']

/** The same controls appear in the builder, the audience preview, and the live form. */
export function FieldControl({
  field,
  value,
  onChange,
}: {
  field: Field
  value: unknown
  onChange: (value: unknown) => void
}) {
  const { t } = useTranslation('databases')
  const helpId = useId()
  const label = field.required ? (
    <>
      {field.label}{' '}
      <span aria-hidden className="text-danger-text">
        *
      </span>
    </>
  ) : (
    field.label
  )
  if (field.type === 'checkbox') {
    return (
      <div className="grid gap-1.5">
        <Checkbox
          checked={value === true}
          onCheckedChange={(checked) => onChange(checked === true)}
          required={field.required}
          aria-describedby={field.help_text ? helpId : undefined}
          label={label}
        />
        {field.help_text && (
          <p id={helpId} className="text-xs text-fg-subtle">
            {field.help_text}
          </p>
        )}
      </div>
    )
  }
  if (field.type === 'multi_select' || field.type === 'person') {
    const selected = Array.isArray(value) ? value : []
    return (
      <fieldset className="grid gap-1.5" aria-describedby={field.help_text ? helpId : undefined}>
        <legend className="mb-2 text-sm font-semibold">{label}</legend>
        <div className="grid max-h-48 gap-2 overflow-y-auto p-1">
          {field.choices.map((choice) => (
            <Checkbox
              key={choice.id}
              label={choice.name}
              checked={selected.includes(choice.id)}
              onCheckedChange={(checked) =>
                onChange(
                  checked ? [...selected, choice.id] : selected.filter((id) => id !== choice.id),
                )
              }
            />
          ))}
          {!field.choices.length && (
            <p className="text-sm text-fg-subtle">{t('forms.noChoices')}</p>
          )}
        </div>
        {field.help_text && (
          <p id={helpId} className="text-xs text-fg-subtle">
            {field.help_text}
          </p>
        )}
      </fieldset>
    )
  }
  const text = typeof value === 'string' ? value : ''
  return (
    <FormField label={label} help={field.help_text} className="break-words">
      {field.type === 'select' || field.type === 'status' ? (
        <Select
          value={text}
          onChange={(event) => onChange(event.target.value || null)}
          required={field.required}
        >
          <option value="">{t('forms.choose')}</option>
          {field.choices.map((choice) => (
            <option key={choice.id} value={choice.id}>
              {choice.name}
            </option>
          ))}
        </Select>
      ) : field.type === 'text' ? (
        <Textarea
          rows={3}
          required={field.required}
          value={text}
          maxLength={10000}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <ScalarInput field={field} value={value} onChange={onChange} />
      )}
    </FormField>
  )
}

function ScalarInput({ field, value, onChange }: Parameters<typeof FieldControl>[0]) {
  const type = ['number', 'date', 'email', 'url'].includes(field.type) ? field.type : 'text'
  const date = value as { start?: string } | null
  const displayed =
    type === 'date'
      ? (date?.start?.slice(0, 10) ?? '')
      : typeof value === 'string' || typeof value === 'number'
        ? value
        : ''
  return (
    <Input
      type={type}
      required={field.required}
      className={cn(type === 'date' && 'appearance-none')}
      value={displayed}
      maxLength={type === 'email' ? 320 : type === 'url' ? 2048 : 255}
      step={type === 'number' ? 'any' : undefined}
      onChange={(event) => {
        const entered = event.target.value
        if (type === 'date') onChange(entered ? { start: entered, end: null } : null)
        else if (type === 'number') onChange(entered ? event.target.valueAsNumber : null)
        else onChange(entered)
      }}
    />
  )
}
