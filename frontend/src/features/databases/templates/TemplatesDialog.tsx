import { useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, LayoutTemplate, PencilLine, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { invalidateDatabase } from '../api'
import { useDatabaseContext } from '../context'
import type { Template } from '../model/types'
import { PropertyField } from '../row/PropertyField'

// Relations and files point at content with its own access: templates leave them out.
const TEMPLATE_TYPES = new Set([
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
  'person',
])

/** The row templates of a database: a list, and a form for one. */
export function TemplatesDialog({ startNew, onClose }: { startNew: boolean; onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const [editing, setEditing] = useState<Template | 'new' | null>(startNew ? 'new' : null)
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-140 flex-col">
        {editing ? (
          <TemplateForm
            template={editing === 'new' ? null : editing}
            onBack={() =>
              startNew && editing === 'new' && !database.templates.length
                ? onClose()
                : setEditing(null)
            }
          />
        ) : (
          <>
            <DialogHeader title={t('templates.title')} />
            <DialogBody className="min-h-0 overflow-y-auto">
              <p>{t('templates.lead')}</p>
              <TemplateList onEdit={setEditing} />
            </DialogBody>
            <DialogFooter>
              <Button variant="primary" onClick={() => setEditing('new')}>
                <Plus aria-hidden className="size-3.5" />
                {t('templates.new')}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

function TemplateList({ onEdit }: { onEdit: (template: Template) => void }) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  async function remove(template: Template) {
    try {
      await unwrap(
        api.DELETE('/api/v1/database-templates/{template_id}', {
          params: { path: { template_id: template.id } },
        }),
      )
      void invalidateDatabase(queryClient, database.id)
      notify({ title: t('templates.deleted', { name: template.name }) })
    } catch (error) {
      notify({
        tone: 'error',
        title: t('templates.deleteFailed'),
        description: errorMessage(error),
      })
    }
  }
  if (!database.templates.length) return <p className="text-fg-subtle">{t('templates.empty')}</p>
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {database.templates.map((template) => (
        <li key={template.id} className="flex items-center gap-2 px-3 py-2 text-fg">
          {template.icon ? (
            <span aria-hidden>{template.icon}</span>
          ) : (
            <LayoutTemplate aria-hidden className="size-4 text-fg-subtle" />
          )}
          <span className="min-w-0 flex-1 truncate font-medium">{template.name}</span>
          <IconButton
            label={t('templates.edit', { name: template.name })}
            icon={<PencilLine aria-hidden className="size-3.5" />}
            onClick={() => onEdit(template)}
          />
          <IconButton
            label={t('templates.delete', { name: template.name })}
            icon={<Trash2 aria-hidden className="size-3.5" />}
            onClick={() => void remove(template)}
          />
        </li>
      ))}
    </ul>
  )
}

function TemplateForm({ template, onBack }: { template: Template | null; onBack: () => void }) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [name, setName] = useState(template?.name ?? '')
  const [title, setTitle] = useState(template?.title ?? '')
  const [body, setBody] = useState(template?.body ?? '')
  const [values, setValues] = useState<Record<string, unknown>>(template?.values ?? {})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const properties = database.properties.filter((prop) => TEMPLATE_TYPES.has(prop.type))

  async function save() {
    setSaving(true)
    setError(null)
    const payload = { name: name.trim(), title: title.trim(), body, values }
    try {
      if (template) {
        await unwrap(
          api.PATCH('/api/v1/database-templates/{template_id}', {
            params: { path: { template_id: template.id } },
            body: payload,
          }),
        )
      } else {
        await unwrap(
          api.POST('/api/v1/databases/{database_id}/templates', {
            params: { path: { database_id: database.id } },
            body: payload,
          }),
        )
      }
      await invalidateDatabase(queryClient, database.id)
      notify({ title: t('templates.saved', { name: payload.name }) })
      onBack()
    } catch (failure) {
      setError(failure)
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="contents"
      onSubmit={(event) => {
        event.preventDefault()
        void save()
      }}
    >
      <DialogHeader title={template ? t('templates.editTitle') : t('templates.newTitle')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
        <FormField label={t('templates.name')}>
          <Input
            autoFocus
            required
            value={name}
            maxLength={120}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <FormField label={t('templates.rowTitle')} optional>
          <Input value={title} maxLength={255} onChange={(event) => setTitle(event.target.value)} />
        </FormField>
        <fieldset className="grid gap-0.5">
          <legend className="mb-1.5 text-sm font-semibold text-fg">{t('templates.values')}</legend>
          {properties.map((prop) => (
            <PropertyField
              key={prop.id}
              prop={prop}
              value={values[prop.id] ?? null}
              editable
              rowLevel={database.level_rank}
              pageId={database.id}
              onChange={(display) =>
                setValues((current) => {
                  const next = { ...current }
                  if (display === null || (Array.isArray(display) && display.length === 0))
                    delete next[prop.id]
                  else next[prop.id] = display
                  return next
                })
              }
            />
          ))}
        </fieldset>
        {template?.has_content ? (
          <p className="text-sm text-fg-subtle">{t('templates.contentHelp')}</p>
        ) : (
          <FormField label={t('templates.body')} help={t('templates.bodyHelp')} optional>
            <Textarea rows={5} value={body} onChange={(event) => setBody(event.target.value)} />
          </FormField>
        )}
      </DialogBody>
      <DialogFooter>
        <Button variant="ghost" className="mr-auto" onClick={onBack}>
          <ChevronLeft aria-hidden className="size-3.5" />
          {t('templates.back')}
        </Button>
        <Button type="submit" variant="primary" loading={saving} disabled={!name.trim()}>
          {t('templates.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
