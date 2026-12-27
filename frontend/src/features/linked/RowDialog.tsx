import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { troubleOf, useLinkedRowNow, useUpdateLinkedRow } from './api'
import type { LinkedProperty, LinkedRow, LinkedServer } from './api'
import { changesOf, draftOf, editableHere } from './cells'
import type { Draft } from './cells'
import { Cell } from './LinkedDatabase'
import { linkedPaths } from './paths'

/**
 * One row of a linked server. What is written here goes to that server and nowhere else, and
 * never over a change somebody made there meanwhile.
 */
export function RowDialog({
  server,
  row: opened,
  properties,
  canEdit,
  onClose,
}: {
  server: LinkedServer
  row: LinkedRow
  properties: LinkedProperty[]
  canEdit: boolean
  onClose: () => void
}) {
  const { t } = useTranslation('linked')
  const notify = useToast()
  // The row as it was when it was opened: the version its changes are for.
  const [row, setRow] = useState(opened)
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [wrong, setWrong] = useState<string | null>(null)
  const update = useUpdateLinkedRow(server.id, row)
  const editing = canEdit && properties.some((property) => editableHere(property, row))
  const trouble = update.error ? troubleOf(update.error) : null
  const now = useLinkedRowNow(server.id, row, trouble === 'changed')
  const save = () => {
    const changes = changesOf(properties, row, drafts)
    if ('wrong' in changes) return setWrong(changes.wrong)
    setWrong(null)
    if (changes.title === undefined && !Object.keys(changes.values).length) return onClose()
    update.mutate(changes, {
      onSuccess: () => {
        notify({ title: t('row.saved', { name: server.name }) })
        onClose()
      },
    })
  }
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] flex-col"
        aria-describedby={undefined}
      >
        <DialogHeader title={row.title || t('untitled')} />
        <form
          className="flex min-h-0 flex-1 flex-col"
          onSubmit={(event) => {
            event.preventDefault()
            save()
          }}
        >
          <DialogBody className="min-h-0 flex-1 space-y-4 overflow-y-auto">
            <p className="text-sm">
              {t(editing ? 'row.where' : 'row.whereRead', { name: server.name })}
            </p>
            {trouble === 'changed' ? (
              <div className="grid justify-items-start gap-2">
                <FormAlert>{t('row.changed')}</FormAlert>
                {now.isError ? (
                  <FormAlert>
                    {t(`trouble.${troubleOf(now.error)}.title`, { name: server.name })}
                  </FormAlert>
                ) : null}
                <Button
                  size="sm"
                  disabled={!now.data}
                  onClick={() => {
                    if (!now.data) return
                    setRow(now.data)
                    setDrafts({})
                    update.reset()
                  }}
                >
                  {t('row.reload')}
                </Button>
              </div>
            ) : trouble ? (
              <FormAlert>
                {trouble === 'here'
                  ? errorMessage(update.error)
                  : t(`trouble.${trouble}.body`, { name: server.name })}
              </FormAlert>
            ) : null}
            {properties.map((property) =>
              canEdit && editableHere(property, row) ? (
                <Field
                  key={property.id}
                  property={property}
                  draft={drafts[property.id] ?? draftOf(property, row)}
                  error={wrong === property.id ? t('row.notNumber') : undefined}
                  onChange={(draft) => setDrafts((all) => ({ ...all, [property.id]: draft }))}
                />
              ) : property.type === 'title' ? null : (
                <div key={property.id} className="grid gap-1">
                  <span className="text-sm font-semibold text-fg">{property.name}</span>
                  <span className="min-h-5 text-md wrap-anywhere">
                    <Cell property={property} row={row} />
                  </span>
                </div>
              ),
            )}
          </DialogBody>
          <DialogFooter>
            <Button asChild className="mr-auto">
              <Link to={linkedPaths.page(server.id, row.id)}>{t('row.page')}</Link>
            </Button>
            <Button onClick={onClose}>{t(editing ? 'row.cancel' : 'row.close')}</Button>
            {editing ? (
              <Button
                type="submit"
                variant="primary"
                loading={update.isPending}
                disabled={trouble === 'changed'}
              >
                {t('row.save')}
              </Button>
            ) : null}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

const INPUT_TYPES: Record<string, string> = {
  date: 'date',
  url: 'url',
  email: 'email',
  phone: 'tel',
}

function Field({
  property,
  draft,
  error,
  onChange,
}: {
  property: LinkedProperty
  draft: Draft
  error?: string
  onChange: (draft: Draft) => void
}) {
  const { t } = useTranslation('linked')
  if (typeof draft === 'boolean')
    return (
      <Checkbox
        label={property.name}
        checked={draft}
        onCheckedChange={(checked) => onChange(checked === true)}
      />
    )
  return (
    <FormField label={property.name} error={error}>
      {property.type === 'select' || property.type === 'status' ? (
        <Select value={draft} onChange={(event) => onChange(event.target.value)}>
          <option value="">{t('row.none')}</option>
          {property.options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.name}
            </option>
          ))}
        </Select>
      ) : (
        <Input
          type={INPUT_TYPES[property.type] ?? 'text'}
          inputMode={property.type === 'number' ? 'decimal' : undefined}
          value={draft}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </FormField>
  )
}
