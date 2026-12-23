import { useMutation } from '@tanstack/react-query'
import { CheckCircle2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import type { Schemas } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { FieldControl } from './FieldControl'
import type { Field } from './FieldControl'
import { shownFields } from './conditions'

type Content = Schemas['FormContent']
type Receipt = Schemas['FormReceipt'] | Schemas['InternalFormReceipt']

export function FormHeading({ data }: { data: Content }) {
  return (
    <header className="grid gap-3">
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display break-words text-balance sm:text-4xl">
        {data.title}
      </h1>
      {data.description && (
        <p className="text-md break-words whitespace-pre-wrap text-fg-muted">{data.description}</p>
      )}
    </header>
  )
}

export function RespondentForm({
  data,
  submit,
}: {
  data: Content
  submit: (values: Record<string, unknown>) => Promise<Receipt>
}) {
  const { t, i18n } = useTranslation('databases')
  const [values, setValues] = useState<Record<string, unknown>>({})
  const shown = shownFields(data.fields, values)
  const submission = useMutation({
    mutationFn: () =>
      // What was typed in a field that went away is not sent.
      submit(
        Object.fromEntries(
          Object.entries(values).filter(([id]) => shown.some((field) => field.id === id)),
        ),
      ),
    onSuccess: ({ redirect_url }) => {
      if (!redirect_url) return
      const url = URL.parse(redirect_url)
      if (url?.protocol === 'https:' || url?.protocol === 'http:') window.location.assign(url)
    },
  })

  if (submission.data) {
    const submitted = 'values' in submission.data ? submission.data.values : {}
    const fields = data.fields.filter((field) => Object.hasOwn(submitted, field.id))
    return (
      <div className="mt-8 grid gap-5">
        <div
          role="status"
          className="flex items-start gap-3 rounded-md border border-border bg-subtle p-4"
        >
          <CheckCircle2 aria-hidden className="size-5 shrink-0 text-success-text" />
          <p className="break-words whitespace-pre-wrap">
            {submission.data.confirmation || t('forms.received')}
          </p>
        </div>
        {fields.length > 0 && (
          <section className="grid gap-3">
            <h2 className="text-lg font-semibold">{t('forms.yourResponse')}</h2>
            <dl className="grid gap-3">
              {fields.map((field) => {
                const value = submitted[field.id]
                return (
                  <div key={field.id}>
                    <dt className="text-sm font-semibold break-words">{field.label}</dt>
                    <dd className="break-words whitespace-pre-wrap text-fg-muted">
                      {typeof value === 'boolean'
                        ? t(value ? 'forms.yes' : 'forms.no')
                        : responseText(field, value, i18n.language)}
                    </dd>
                  </div>
                )
              })}
            </dl>
          </section>
        )}
      </div>
    )
  }
  const error = submission.error
  const errorText = isApiError(error, 404)
    ? t('forms.unavailable')
    : isApiError(error, 429)
      ? t('forms.throttled')
      : isApiError(error) && error.code === 'database_form.required'
        ? t('forms.requiredError', { field: String(error.params.field ?? '') })
        : isApiError(error, 422)
          ? t('forms.invalid')
          : t('forms.submitError')
  return (
    <form
      className="mt-8"
      onSubmit={(event) => {
        event.preventDefault()
        submission.mutate()
      }}
    >
      <fieldset disabled={submission.isPending} className="grid gap-5">
        {shown.map((field) => (
          <FieldControl
            key={field.id}
            field={field}
            value={Object.hasOwn(values, field.id) ? values[field.id] : field.default}
            onChange={(value) => setValues((current) => ({ ...current, [field.id]: value }))}
          />
        ))}
        {submission.isError && (
          <p role="alert" className="text-sm text-danger-text">
            {errorText}
          </p>
        )}
        <div>
          <Button type="submit" variant="primary" loading={submission.isPending}>
            {t('forms.submit')}
          </Button>
        </div>
      </fieldset>
    </form>
  )
}

function responseText(field: Field, value: unknown, locale: string): string {
  if (field.choices.length) {
    const ids = Array.isArray(value) ? value : [value]
    return field.choices
      .filter((choice) => ids.includes(choice.id))
      .map((choice) => choice.name)
      .join(', ')
  }
  if (field.type === 'date') {
    const date = value as { start: string; end: string | null } | null
    if (!date?.start) return ''
    const format = (iso: string) => new Date(iso).toLocaleDateString(locale, { timeZone: 'UTC' })
    return date.end ? `${format(date.start)} – ${format(date.end)}` : format(date.start)
  }
  return typeof value === 'number'
    ? value.toLocaleString(locale)
    : typeof value === 'string'
      ? value
      : ''
}
