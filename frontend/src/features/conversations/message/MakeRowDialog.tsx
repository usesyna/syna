import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import {
  databaseKeys,
  queryPickerRows,
  useDatabase,
  useWorkspaceDatabases,
} from '@/features/databases/api'
import { optionsOf } from '@/features/databases/model/types'
import type { Property } from '@/features/databases/model/types'
import type { Message } from '../api'

const LAST = 'syna.message.row.database.'
const FIELDS = new Set(['relation', 'select', 'status', 'date'])
// The rest is filled in on the row.
const MAX_FIELDS = 6

function remembered(workspaceId: string): string {
  try {
    return window.localStorage.getItem(LAST + workspaceId) ?? ''
  } catch {
    return ''
  }
}

function firstLine(text: string): string {
  const line = text.split('\n').find((part) => part.trim()) ?? ''
  return line
    .replace(/\[\[[a-z]+(:[^\]]*)?\]\]/g, '')
    .replace(/^[\s#>*-]+/, '')
    .trim()
    .slice(0, 120)
}

/** Makes a task, a decision or any other row from a message. */
export function MakeRowDialog({
  message,
  workspaceId,
  onClose,
  onDone,
  restoreFocus,
}: {
  message: Message
  workspaceId: string
  onClose: () => void
  onDone: (text: string) => void
  restoreFocus: () => void
}) {
  const { t } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const queryClient = useQueryClient()
  const databases = useWorkspaceDatabases(workspaceId)
  const [chosen, setChosen] = useState(() => remembered(workspaceId))
  const list = [...(databases.data ?? [])].sort((a, b) => a.title.localeCompare(b.title))
  const databaseId = list.some((item) => item.id === chosen) ? chosen : ''
  const database = useDatabase(databaseId || undefined).data
  const [title, setTitle] = useState(() => firstLine(message.body || message.forwarded?.body || ''))
  const [values, setValues] = useState<Record<string, string>>({})
  const fields = (database?.properties ?? [])
    .filter((prop) => FIELDS.has(prop.type))
    .slice(0, MAX_FIELDS)
  const make = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/messages/{message_id}/rows', {
          params: { path: { message_id: message.id } },
          body: {
            database_id: databaseId,
            title: title.trim(),
            values: Object.fromEntries(
              fields
                .filter((prop) => values[prop.id])
                .map((prop) => [
                  prop.id,
                  prop.type === 'relation' ? [values[prop.id]] : values[prop.id],
                ]),
            ),
          },
        }),
      ),
    onSuccess: () => {
      try {
        window.localStorage.setItem(LAST + workspaceId, databaseId)
      } catch {
        // Without storage the database is chosen again next time.
      }
      for (const queryKey of [databaseKeys.all, ['tasks'], ['home'], ['inbox']]) {
        void queryClient.invalidateQueries({ queryKey })
      }
      onDone(t('rows.made', { name: database?.title }))
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-110 flex-col"
        onCloseAutoFocus={restoreFocus}
      >
        <form
          className="contents"
          onSubmit={(event) => {
            event.preventDefault()
            if (databaseId && !make.isPending) make.mutate()
          }}
        >
          <DialogHeader title={t('rows.make')} />
          <DialogBody className="grid min-h-0 gap-3 overflow-y-auto">
            <DialogDescription className="text-sm">{t('rows.lead')}</DialogDescription>
            {make.isError ? <FormAlert>{errorMessage(make.error)}</FormAlert> : null}
            <FormField label={t('rows.database')}>
              <Select
                required
                value={databaseId}
                onChange={(event) => {
                  setChosen(event.target.value)
                  setValues({})
                }}
              >
                <option value="">{t('rows.choose')}</option>
                {list.map((item) => (
                  <option key={item.id} value={item.id}>
                    {[item.icon, item.title || t('rows.untitled')].filter(Boolean).join(' ')}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('rows.title')}>
              <Input
                value={title}
                maxLength={255}
                onChange={(event) => setTitle(event.target.value)}
              />
            </FormField>
            {fields.map((prop) => (
              <FormField key={prop.id} label={prop.name} optional>
                <Field
                  prop={prop}
                  value={values[prop.id] ?? ''}
                  onChange={(value) => setValues((current) => ({ ...current, [prop.id]: value }))}
                />
              </FormField>
            ))}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">{common('ui.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" disabled={!databaseId} loading={make.isPending}>
              {t('rows.confirm')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function Field({
  prop,
  value,
  onChange,
  ...labelled
}: {
  prop: Property
  value: string
  onChange: (value: string) => void
}) {
  const client = useQueryClient()
  const target =
    prop.type === 'relation' ? (prop.config as { database_id?: string }).database_id : undefined
  const related = useQuery({
    queryKey: databaseKeys.picker(target ?? '', ''),
    queryFn: ({ signal }) => queryPickerRows(client, target!, { limit: 100 }, signal),
    enabled: Boolean(target),
    staleTime: 30_000,
  })
  if (prop.type === 'date') {
    return (
      <Input
        {...labelled}
        type="date"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    )
  }
  const options = target
    ? (related.data?.rows ?? []).map((row) => ({ id: row.id, name: row.title }))
    : optionsOf(prop)
  return (
    <Select {...labelled} value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="" />
      {options.map((option) => (
        <option key={option.id} value={option.id}>
          {option.name}
        </option>
      ))}
    </Select>
  )
}
