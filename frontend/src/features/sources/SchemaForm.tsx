import { ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { PasswordInput } from '@/components/PasswordInput'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, Select, Textarea } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import type { SecretField } from './api'
import { fieldText } from './fieldText'
import type { FieldScope } from './fieldText'
import { getAt, setAt } from './formModel'
import type { FieldError, FieldSpec, FormValues } from './formModel'

interface SchemaFormProps {
  connector: string
  scope: FieldScope
  fields: FieldSpec[]
  values: FormValues
  onChange: (values: FormValues) => void
  errors?: Record<string, FieldError>
  /** Paths left out, such as the field filled by discovery. */
  hidden?: string[]
  disabled?: boolean
  /** Tuck rarely changed settings away under "More settings". */
  collapseAdvanced?: boolean
}

/** Rarely changed: optional text or numbers that already have a value, and nested groups. */
export function isAdvanced(field: FieldSpec): boolean {
  if (field.kind === 'group') return true
  if (field.required || (field.kind !== 'text' && field.kind !== 'number')) return false
  return (
    field.defaultValue !== null && field.defaultValue !== undefined && field.defaultValue !== ''
  )
}

/** A settings form generated from the JSON Schema of a connector. */
export function SchemaForm({
  connector,
  scope,
  fields,
  values,
  onChange,
  errors = {},
  hidden = [],
  disabled,
  collapseAdvanced = false,
}: SchemaFormProps) {
  const { t } = useTranslation('sources')
  const visible = fields.filter((field) => !hidden.includes(field.path))
  const main = collapseAdvanced ? visible.filter((field) => !isAdvanced(field)) : visible
  const advanced = collapseAdvanced ? visible.filter(isAdvanced) : []
  const advancedError = advanced.some((field) =>
    Object.keys(errors).some((path) => path === field.path || path.startsWith(`${field.path}.`)),
  )
  const render = (field: FieldSpec) => (
    <SchemaField
      key={field.path}
      connector={connector}
      scope={scope}
      field={field}
      values={values}
      onChange={onChange}
      errors={errors}
      disabled={disabled}
    />
  )
  return (
    <div className="grid gap-5">
      {main.map(render)}
      {advanced.length > 0 ? (
        <details className="group/more" open={advancedError || undefined}>
          <summary className="inline-flex cursor-pointer items-center gap-1 text-sm font-semibold text-fg-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
            <ChevronRight
              aria-hidden
              className={cn(
                iconSm,
                'transition-transform duration-(--duration-fast) ease-out group-open/more:rotate-90 motion-reduce:transition-none',
              )}
            />
            {t('form.more', { count: advanced.length })}
          </summary>
          <div className="mt-4 grid gap-5 border-l border-border pl-4">{advanced.map(render)}</div>
        </details>
      ) : null}
    </div>
  )
}

interface SchemaFieldProps {
  connector: string
  scope: FieldScope
  field: FieldSpec
  values: FormValues
  onChange: (values: FormValues) => void
  errors: Record<string, FieldError>
  disabled?: boolean
}

function SchemaField({
  connector,
  scope,
  field,
  values,
  onChange,
  errors,
  disabled,
}: SchemaFieldProps) {
  const { t, i18n } = useTranslation('sources')
  const text = fieldText(i18n.language, connector, scope, field.path, {
    title: field.title,
    help: field.description,
  })
  const value = getAt(values, field.path)
  const set = (next: unknown) => onChange(setAt(values, field.path, next))
  const error = errors[field.path]
  const errorText = error
    ? t(`form.errors.${error.key}`, 'params' in error ? error.params : {})
    : undefined

  if (field.kind === 'group') {
    return (
      <fieldset className="grid gap-4">
        <legend className="mb-1 text-sm font-semibold">{text.title}</legend>
        {text.help ? <p className="-mt-3 text-xs text-fg-subtle">{text.help}</p> : null}
        {field.fields.map((child) => (
          <SchemaField
            key={child.path}
            connector={connector}
            scope={scope}
            field={child}
            values={values}
            onChange={onChange}
            errors={errors}
            disabled={disabled}
          />
        ))}
      </fieldset>
    )
  }

  if (field.kind === 'boolean') {
    return (
      <div className="grid gap-1">
        <Switch
          label={<span className="text-sm font-semibold">{text.title}</span>}
          checked={value === true}
          onCheckedChange={(checked) => set(checked)}
          disabled={disabled}
        />
        {text.help ? (
          <p className="pl-9.5 text-xs leading-snug text-fg-subtle">{text.help}</p>
        ) : null}
      </div>
    )
  }

  const placeholder = field.example ? t('form.example', { value: field.example }) : undefined
  const help =
    field.kind === 'list' ? [text.help, t('form.onePerLine')].filter(Boolean).join(' ') : text.help

  return (
    <FormField label={text.title} optional={!field.required} help={help} error={errorText}>
      {field.kind === 'enum' ? (
        <Select
          value={String(value ?? '')}
          onChange={(event) => set(event.target.value)}
          disabled={disabled}
        >
          {field.required ? null : <option value="">{t('form.none')}</option>}
          {field.options.map((option) => (
            <option key={option} value={option}>
              {t(`options.${option}`, { defaultValue: option })}
            </option>
          ))}
        </Select>
      ) : field.kind === 'list' ? (
        <Textarea
          rows={3}
          spellCheck={false}
          value={(Array.isArray(value) ? value : []).join('\n')}
          onChange={(event) => set(event.target.value.split('\n'))}
          placeholder={field.example?.split(', ').join('\n')}
          disabled={disabled}
          className="font-mono text-sm"
        />
      ) : field.kind === 'textarea' ? (
        <Textarea
          rows={4}
          value={String(value ?? '')}
          onChange={(event) => set(event.target.value)}
          placeholder={placeholder}
          disabled={disabled}
        />
      ) : (
        <Input
          type={field.kind === 'date' ? 'date' : 'text'}
          inputMode={field.kind === 'number' ? 'numeric' : undefined}
          spellCheck={false}
          value={String(value ?? '')}
          onChange={(event) => set(event.target.value)}
          placeholder={placeholder}
          disabled={disabled}
          className={field.kind === 'date' ? 'w-48' : undefined}
        />
      )}
    </FormField>
  )
}

// --- Secrets ------------------------------------------------------------------

interface SecretFormProps {
  connector: string
  fields: SecretField[]
  /** Which secrets are saved already. */
  saved: Record<string, boolean>
  values: Record<string, string>
  onChange: (values: Record<string, string>) => void
  /** Secrets to clear on save. */
  cleared?: string[]
  onClear?: (name: string, clear: boolean) => void
  errors?: Record<string, boolean>
  disabled?: boolean
}

/** Credentials are write-only: the form says whether each is set, never what it is. */
export function SecretForm({
  connector,
  fields,
  saved,
  values,
  onChange,
  cleared = [],
  onClear,
  errors = {},
  disabled,
}: SecretFormProps) {
  const { t, i18n } = useTranslation('sources')
  return (
    <div className="grid gap-5">
      {fields.map((field) => {
        const text = fieldText(i18n.language, connector, { kind: 'secrets' }, field.name, {
          title: field.title,
          help: field.description,
        })
        const isSaved = Boolean(saved[field.name]) && !cleared.includes(field.name)
        const value = values[field.name] ?? ''
        const long = field.name.endsWith('_json') || field.name === 'ssh_private_key'
        const status = isSaved ? (
          <Badge tone="success">{t('secrets.set')}</Badge>
        ) : (
          <Badge>{t('secrets.notSet')}</Badge>
        )
        return (
          <FormField
            key={field.name}
            label={
              <span className="inline-flex items-center gap-2">
                {text.title}
                {status}
              </span>
            }
            optional={!field.required}
            help={text.help}
            error={errors[field.name] ? t('form.errors.required') : undefined}
          >
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                {long ? (
                  <Textarea
                    rows={4}
                    spellCheck={false}
                    autoComplete="off"
                    value={value}
                    onChange={(event) => onChange({ ...values, [field.name]: event.target.value })}
                    placeholder={isSaved ? t('secrets.replace') : undefined}
                    disabled={disabled}
                    className="font-mono text-xs"
                  />
                ) : (
                  <PasswordInput
                    autoComplete="new-password"
                    spellCheck={false}
                    value={value}
                    onChange={(event) => onChange({ ...values, [field.name]: event.target.value })}
                    placeholder={isSaved ? t('secrets.replace') : undefined}
                    disabled={disabled}
                  />
                )}
              </div>
              {onClear && saved[field.name] && !field.required ? (
                <Button
                  variant="ghost"
                  onClick={() => onClear(field.name, !cleared.includes(field.name))}
                  disabled={disabled}
                >
                  {cleared.includes(field.name) ? t('secrets.keep') : t('secrets.clear')}
                </Button>
              ) : null}
            </div>
          </FormField>
        )
      })}
    </div>
  )
}

/** Secrets to send: what was typed, plus null for the ones to clear. */
export function secretPayload(
  values: Record<string, string>,
  cleared: string[] = [],
): Record<string, string | null> {
  const payload: Record<string, string | null> = {}
  for (const [name, value] of Object.entries(values)) if (value.trim()) payload[name] = value
  for (const name of cleared) if (!(name in payload)) payload[name] = null
  return payload
}

/** Required secrets that are neither saved nor typed. */
export function missingSecrets(
  fields: SecretField[],
  saved: Record<string, boolean>,
  values: Record<string, string>,
): Record<string, boolean> {
  return Object.fromEntries(
    fields
      .filter((field) => field.required && !saved[field.name] && !values[field.name]?.trim())
      .map((field) => [field.name, true]),
  )
}
