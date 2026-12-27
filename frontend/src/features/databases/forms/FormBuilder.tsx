import { useMutation } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, ChevronDown, Trash2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import type { Schemas } from '@/api/client'
import { Button, IconButton } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Checkbox, Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select, Textarea } from '@/components/ui/Input'
import type { Property } from '../model/types'
import { OPTION_TYPES, optionsOf } from '../model/types'
import { conditionSources, keepValidConditions, shownFields } from './conditions'
import { FieldControl } from './FieldControl'

type Settings = Schemas['FormSettings']
type Setup = Schemas['FormFieldSettings']
type Preview = Schemas['FormPreview']
type State = Schemas['FormEditorState']
type Choice = Schemas['FormChoice']

const SUPPORTED_TYPES = new Set([
  'title',
  'text',
  'number',
  'date',
  'select',
  'multi_select',
  'status',
  'checkbox',
  'url',
  'email',
  'person',
])

function newField(property: Property): Setup {
  return {
    property_id: property.id,
    property_type: property.type,
    default: null,
    hidden: false,
    label: '',
    help_text: '',
    required: property.type === 'title',
    option_ids: optionsOf(property).map((option) => option.id),
    show_when: null,
  }
}

export function FormBuilder({
  state,
  properties,
  people,
  internalUrl,
  save,
  setAccepting,
  preview,
  publish,
  revoke,
}: {
  state: State
  properties: Property[]
  people: Choice[]
  internalUrl: string
  save: (settings: Settings) => Promise<State>
  setAccepting: (enabled: boolean) => Promise<State>
  preview: () => Promise<Preview>
  publish: (digest: string) => Promise<State>
  revoke: () => Promise<void>
}) {
  const { t } = useTranslation('databases')
  const sectionId = useId()
  const [draft, setDraft] = useState<Settings>(state.settings)
  const [audience, setAudience] = useState<Preview | null>(null)
  const [previewValues, setPreviewValues] = useState<Record<string, unknown>>({})
  const [saved, setSaved] = useState(false)
  const settings = state.settings
  const fields = draft.fields ?? []
  const available = properties.filter(
    (property) =>
      SUPPORTED_TYPES.has(property.type) &&
      !property.deleted_at &&
      !fields.some((field) => field.property_id === property.id),
  )
  const dirty = JSON.stringify(settings) !== JSON.stringify(draft)

  const saving = useMutation({
    mutationFn: save,
    onSuccess: (updated, sent) => {
      setDraft((current) => (sent === current ? updated.settings : current))
      setSaved(true)
    },
  })
  const accepting = useMutation({
    mutationFn: setAccepting,
    onSuccess: (updated) => {
      setDraft((current) => ({ ...current, enabled: updated.settings.enabled }))
    },
  })
  const previewing = useMutation({
    mutationFn: preview,
    onSuccess: (value) => {
      setPreviewValues({})
      setAudience(value)
    },
  })
  const publishing = useMutation({ mutationFn: publish, onSuccess: () => setAudience(null) })
  const revoking = useMutation({ mutationFn: revoke })
  const busy =
    saving.isPending ||
    accepting.isPending ||
    previewing.isPending ||
    publishing.isPending ||
    revoking.isPending
  const error = saving.error ?? previewing.error ?? publishing.error ?? revoking.error

  function change(patch: Partial<Settings>) {
    setSaved(false)
    setDraft((current) => ({
      ...current,
      ...patch,
      ...(patch.fields ? { fields: keepValidConditions(patch.fields) } : {}),
    }))
  }
  function updateField(index: number, patch: Partial<Setup>) {
    change({ fields: fields.map((field, at) => (at === index ? { ...field, ...patch } : field)) })
  }
  function moveField(index: number, step: number) {
    const next = [...fields]
    const [field] = next.splice(index, 1)
    next.splice(index + step, 0, field!)
    change({ fields: next })
  }

  return (
    <div className="mx-auto grid max-w-(--measure) gap-8 px-4 py-6 sm:px-0">
      <section aria-labelledby={`${sectionId}-fields`} className="grid gap-4">
        <h2 id={`${sectionId}-fields`} className="text-lg font-semibold">
          {t('forms.fields')}
        </h2>
        {state.needs_attention && (
          <Callout tone="warning" className="text-sm">
            {t('forms.hiddenPersonNeedsAttention')}
          </Callout>
        )}
        <FormField label={t('forms.description')}>
          <Textarea
            value={draft.description ?? ''}
            rows={2}
            maxLength={2000}
            onChange={(event) => change({ description: event.target.value })}
          />
        </FormField>
        {fields.length === 0 && <p className="text-sm text-fg-muted">{t('forms.addFirst')}</p>}
        <ol className="divide-y divide-border rounded-md border border-border empty:hidden">
          {fields.map((field, index) => {
            const property = properties.find(
              (item) => item.id === field.property_id && !item.deleted_at,
            )
            const name = property?.name ?? field.label ?? t('forms.missingField')
            return (
              <li key={field.property_id} className="min-w-0 px-3 py-2">
                <div className="flex min-w-0 items-start gap-1">
                  <details className="group min-w-0 flex-1">
                    <summary className="flex min-w-0 cursor-pointer list-none items-center gap-2 rounded-xs py-1.5 text-sm font-medium focus-visible:shadow-focus focus-visible:outline-none">
                      <ChevronDown
                        aria-hidden
                        className="size-4 shrink-0 -rotate-90 text-fg-subtle group-open:rotate-0"
                      />
                      <span className="min-w-0 break-words">{field.label || name}</span>
                      {field.hidden && (
                        <span className="text-xs text-fg-subtle">{t('forms.hiddenShort')}</span>
                      )}
                    </summary>
                    {property?.type === field.property_type ? (
                      <FieldSettings
                        field={field}
                        property={property}
                        people={people}
                        sources={conditionSources(fields, index)}
                        properties={properties}
                        update={(patch) => updateField(index, patch)}
                      />
                    ) : (
                      <p className="px-2 py-3 text-sm text-danger-text">
                        {t('forms.missingField')}
                      </p>
                    )}
                  </details>
                  <IconButton
                    label={t('forms.moveUp', { field: name })}
                    size="sm"
                    icon={<ArrowUp aria-hidden />}
                    disabled={index === 0}
                    onClick={() => moveField(index, -1)}
                  />
                  <IconButton
                    label={t('forms.moveDown', { field: name })}
                    size="sm"
                    icon={<ArrowDown aria-hidden />}
                    disabled={index === fields.length - 1}
                    onClick={() => moveField(index, 1)}
                  />
                  <IconButton
                    label={t('forms.remove', { field: name })}
                    size="sm"
                    icon={<Trash2 aria-hidden />}
                    onClick={() => change({ fields: fields.filter((item) => item !== field) })}
                  />
                </div>
              </li>
            )
          })}
        </ol>
        <FormField label={t('forms.addField')}>
          <Select
            value=""
            disabled={!available.length}
            onChange={(event) => {
              const property = available.find((item) => item.id === event.target.value)
              if (property) change({ fields: [...fields, newField(property)] })
            }}
          >
            <option value="">{t('forms.chooseProperty')}</option>
            {available.map((property) => (
              <option key={property.id} value={property.id}>
                {property.name}
              </option>
            ))}
          </Select>
        </FormField>
      </section>

      <section
        aria-labelledby={`${sectionId}-response`}
        className="grid gap-4 border-t border-border pt-6"
      >
        <h2 id={`${sectionId}-response`} className="text-lg font-semibold">
          {t('forms.afterSubmit')}
        </h2>
        <FormField label={t('forms.confirmation')}>
          <Textarea
            rows={2}
            value={draft.confirmation ?? ''}
            maxLength={1000}
            placeholder={t('forms.received')}
            onChange={(event) => change({ confirmation: event.target.value })}
          />
        </FormField>
        <FormField label={t('forms.redirect')} help={t('forms.redirectHelp')}>
          <Input
            type="url"
            value={draft.redirect_url ?? ''}
            maxLength={2048}
            onChange={(event) => change({ redirect_url: event.target.value || null })}
          />
        </FormField>
        <details className="rounded-md border border-border px-3 py-2">
          <summary className="cursor-pointer rounded-xs text-sm font-medium focus-visible:shadow-focus focus-visible:outline-none">
            {t('forms.notify')}
            {!!draft.notify_user_ids?.length && (
              <span className="ml-2 text-fg-subtle">{draft.notify_user_ids.length}</span>
            )}
          </summary>
          <div className="mt-3 grid max-h-48 gap-2 overflow-y-auto p-1">
            <p className="text-xs text-fg-subtle">{t('forms.notifyHelp')}</p>
            {people.map((person) => (
              <Checkbox
                key={person.id}
                label={person.name}
                checked={draft.notify_user_ids?.includes(person.id) ?? false}
                onCheckedChange={(checked) => {
                  const chosen = draft.notify_user_ids ?? []
                  change({
                    notify_user_ids: checked
                      ? [...chosen, person.id]
                      : chosen.filter((id) => id !== person.id),
                  })
                }}
              />
            ))}
          </div>
        </details>
        <Checkbox
          label={t('forms.allowInternal')}
          checked={draft.allow_internal ?? false}
          onCheckedChange={(checked) => change({ allow_internal: checked === true })}
        />
        <div className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            disabled={busy || !dirty}
            loading={saving.isPending}
            onClick={() => saving.mutate(draft)}
          >
            {t('forms.save')}
          </Button>
          {saved && !dirty && (
            <span role="status" className="text-sm text-fg-muted">
              {t('forms.saved')}
            </span>
          )}
          {saving.isError && (
            <p role="alert" className="text-sm text-danger-text">
              {t('forms.saveError')}
            </p>
          )}
        </div>
      </section>

      <section
        aria-labelledby={`${sectionId}-sharing`}
        className="grid gap-4 border-t border-border pt-6"
      >
        <h2 id={`${sectionId}-sharing`} className="text-lg font-semibold">
          {t('forms.sharing')}
        </h2>
        <Switch
          label={t('forms.accepting')}
          checked={settings.enabled ?? false}
          disabled={
            busy ||
            (!settings.enabled && (dirty || !settings.fields?.some((field) => !field.hidden)))
          }
          onCheckedChange={(enabled) => accepting.mutate(enabled)}
        />
        {accepting.isError && (
          <p role="alert" className="text-sm text-danger-text">
            {t('forms.acceptingError')}
          </p>
        )}
        {settings.enabled && settings.allow_internal && (
          <ShareAddress address={internalUrl} title={t('forms.internalLink')} />
        )}
        {state.public_active && state.public_url && (
          <ShareAddress address={state.public_url} title={t('forms.publicLink')} />
        )}
        <div className="flex flex-wrap items-center gap-2">
          {!state.public_active && (
            <Button
              type="button"
              variant="secondary"
              disabled={busy || !settings.enabled || dirty}
              loading={previewing.isPending}
              onClick={() => previewing.mutate()}
            >
              {t('forms.preview')}
            </Button>
          )}
          {state.public_url && (
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => revoking.mutate()}
            >
              {t('forms.revoke')}
            </Button>
          )}
        </div>
        {!settings.enabled && <p className="text-sm text-fg-muted">{t('forms.closedHelp')}</p>}
        {isApiError(error, 403) && (
          <p role="alert" className="text-sm text-danger-text">
            {t('forms.publishPolicy')}
          </p>
        )}
        {((previewing.isError && !isApiError(error, 403)) || revoking.isError) && (
          <p role="alert" className="text-sm text-danger-text">
            {t('forms.shareError')}
          </p>
        )}
      </section>

      <Dialog
        open={audience !== null}
        onOpenChange={(open) => {
          if (!open) setAudience(null)
        }}
      >
        {audience && (
          <DialogContent className="flex max-h-[calc(var(--screen)-var(--space-8))] flex-col">
            <DialogHeader title={t('forms.preview')} />
            <DialogBody className="min-h-0 overflow-y-auto">
              <DialogDescription className="text-sm">{t('forms.audience')}</DialogDescription>
              <div className="grid gap-2 text-fg">
                <h3 className="break-words font-semibold">{audience.form.title}</h3>
                {audience.form.description && (
                  <p className="text-sm break-words whitespace-pre-wrap text-fg-muted">
                    {audience.form.description}
                  </p>
                )}
              </div>
              <div className="grid gap-4 text-fg">
                {shownFields(audience.form.fields, previewValues).map((field) => (
                  <FieldControl
                    key={field.id}
                    field={field}
                    value={
                      Object.hasOwn(previewValues, field.id)
                        ? previewValues[field.id]
                        : field.default
                    }
                    onChange={(value) =>
                      setPreviewValues((current) => ({ ...current, [field.id]: value }))
                    }
                  />
                ))}
              </div>
              {publishing.isError && (
                <p role="alert" className="text-sm text-danger-text">
                  {isApiError(publishing.error, 409)
                    ? t('forms.stalePreview')
                    : t('forms.shareError')}
                </p>
              )}
            </DialogBody>
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={() => setAudience(null)}>
                {t('forms.cancel')}
              </Button>
              <Button
                type="button"
                loading={publishing.isPending}
                onClick={() => publishing.mutate(audience.digest)}
              >
                {t('forms.publish')}
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </div>
  )
}

function FieldSettings({
  field,
  property,
  people,
  sources,
  properties,
  update,
}: {
  field: Setup
  property: Property
  people: Choice[]
  /** The fields before it whose answer can show it. */
  sources: Setup[]
  properties: Property[]
  update: (patch: Partial<Setup>) => void
}) {
  const { t } = useTranslation('databases')
  const options = optionsOf(property)
  const choices =
    property.type === 'person'
      ? people
      : options.filter((option) => field.hidden || field.option_ids?.includes(option.id))
  return (
    <div className="grid gap-3 py-3 pr-2 pl-6">
      {!field.hidden && (
        <>
          <FormField label={t('forms.label')}>
            <Input
              value={field.label ?? ''}
              placeholder={property.name}
              maxLength={120}
              onChange={(event) => update({ label: event.target.value })}
            />
          </FormField>
          <FormField label={t('forms.help')}>
            <Input
              value={field.help_text ?? ''}
              maxLength={500}
              onChange={(event) => update({ help_text: event.target.value })}
            />
          </FormField>
          <Checkbox
            label={t('forms.required')}
            checked={field.required ?? false}
            onCheckedChange={(checked) => update({ required: checked === true })}
          />
        </>
      )}
      <Checkbox
        label={t('forms.hidden')}
        checked={field.hidden ?? false}
        onCheckedChange={(checked) =>
          update({
            hidden: checked === true,
            ...(checked && field.property_type === 'checkbox' && field.default === null
              ? { default: false }
              : {}),
          })
        }
      />
      {!field.hidden && OPTION_TYPES.has(property.type) && (
        <fieldset className="grid max-h-40 gap-2 overflow-y-auto rounded-md border border-border px-3 py-2">
          <legend className="px-1 text-xs text-fg-muted">{t('forms.choices')}</legend>
          {options.map((option) => (
            <Checkbox
              key={option.id}
              label={option.name}
              checked={field.option_ids?.includes(option.id) ?? false}
              onCheckedChange={(checked) => {
                const ids = field.option_ids ?? []
                const selected = Array.isArray(field.default) ? field.default : [field.default]
                update({
                  option_ids: checked ? [...ids, option.id] : ids.filter((id) => id !== option.id),
                  ...(!checked && selected.includes(option.id)
                    ? {
                        default: Array.isArray(field.default)
                          ? selected.filter((id) => id !== option.id)
                          : null,
                      }
                    : {}),
                })
              }}
            />
          ))}
        </fieldset>
      )}
      <FieldControl
        field={{
          id: field.property_id,
          type: field.property_type,
          label: field.hidden ? t('forms.fixedValue') : t('forms.default'),
          help_text: '',
          required: false,
          default: null,
          choices,
          show_when: null,
        }}
        value={
          field.hidden && property.type === 'person' && Array.isArray(field.default)
            ? field.default.filter((id) => choices.some((choice) => choice.id === id))
            : field.default
        }
        onChange={(value) => update({ default: value })}
      />
      {!field.hidden && sources.length > 0 && (
        <ConditionSettings
          field={field}
          sources={sources}
          properties={properties}
          update={update}
        />
      )}
      {property.type === 'person' && (
        <p className="text-xs text-fg-subtle">{t('forms.peopleInternal')}</p>
      )}
    </div>
  )
}

function ConditionSettings({
  field,
  sources,
  properties,
  update,
}: {
  field: Setup
  sources: Setup[]
  properties: Property[]
  update: (patch: Partial<Setup>) => void
}) {
  const { t } = useTranslation('databases')
  const condition = field.show_when
  const propertyOf = (id: string) => properties.find((property) => property.id === id)
  const answersOf = (source: Setup) => {
    if (source.property_type === 'checkbox')
      return [
        { id: 'true', name: t('forms.yes') },
        { id: 'false', name: t('forms.no') },
      ]
    const property = propertyOf(source.property_id)
    return (property ? optionsOf(property) : []).filter((option) =>
      source.option_ids?.includes(option.id),
    )
  }
  const source = sources.find((item) => item.property_id === condition?.property_id)
  return (
    <div className="grid gap-2">
      <FormField label={t('forms.showWhen')}>
        <Select
          value={source?.property_id ?? ''}
          onChange={(event) => {
            const next = sources.find((item) => item.property_id === event.target.value)
            const first = next && answersOf(next)[0]
            update({
              show_when: first ? { property_id: next.property_id, values: [first.id] } : null,
            })
          }}
        >
          <option value="">{t('forms.showAlways')}</option>
          {sources.map((item) => (
            <option key={item.property_id} value={item.property_id}>
              {item.label || propertyOf(item.property_id)?.name}
            </option>
          ))}
        </Select>
      </FormField>
      {condition && source && (
        <fieldset className="grid max-h-40 gap-2 overflow-y-auto rounded-md border border-border px-3 py-2">
          <legend className="px-1 text-xs text-fg-muted">{t('forms.showFor')}</legend>
          {answersOf(source).map((answer) => {
            const checked = condition.values.includes(answer.id)
            return (
              <Checkbox
                key={answer.id}
                label={answer.name}
                checked={checked}
                // One answer at least: without any the field would never be shown.
                disabled={checked && condition.values.length === 1}
                onCheckedChange={(on) =>
                  update({
                    show_when: {
                      ...condition,
                      values: on
                        ? [...condition.values, answer.id]
                        : condition.values.filter((id) => id !== answer.id),
                    },
                  })
                }
              />
            )
          })}
        </fieldset>
      )}
    </div>
  )
}

function ShareAddress({ address, title }: { address: string; title: string }) {
  const { t } = useTranslation('databases')
  const [copied, setCopied] = useState(false)
  return (
    <div className="grid gap-2">
      <FormField label={title}>
        <Input value={address} readOnly onFocus={(event) => event.target.select()} />
      </FormField>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => {
            void navigator.clipboard?.writeText(address).then(
              () => setCopied(true),
              () => setCopied(false),
            )
          }}
        >
          {t('forms.copy')}
        </Button>
        {copied && (
          <span role="status" className="text-fg-muted">
            {t('forms.copied')}
          </span>
        )}
      </div>
    </div>
  )
}
