import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { invalidateRows } from '../api'
import { useDatabaseContext } from '../context'
import type { Property, PropertyType, Row } from '../model/types'

/** The types a model can write from the instructions of a property. */
export const FILLABLE: ReadonlySet<PropertyType> = new Set<PropertyType>([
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
])

export const hasInstructions = (prop: Property) =>
  FILLABLE.has(prop.type) && Boolean(prop.config.ai_prompt)

/** What a model writes in a property, whether it does so by itself, and the empty rows now. */
export function AiPropertyDialog({ prop, onClose }: { prop: Property; onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { actions, database } = useDatabaseContext()
  const notify = useToast()
  const [prompt, setPrompt] = useState(String(prop.config.ai_prompt ?? ''))
  const [auto, setAuto] = useState(Boolean(prop.config.ai_auto))
  const [fillNow, setFillNow] = useState(false)
  const written = prompt.trim()

  const save = useMutation({
    mutationFn: async () => {
      const saved = await actions.updateProperty(prop, {
        config: { ...prop.config, ai_prompt: written, ai_auto: auto && Boolean(written) },
      })
      if (!saved) return null
      if (!fillNow || !written) return { queued: 0, remaining: 0 }
      return unwrap(
        api.POST('/api/v1/databases/{database_id}/properties/{property_id}/fill', {
          params: { path: { database_id: database.id, property_id: prop.id } },
          body: {},
        }),
      )
    },
    onSuccess: (result) => {
      if (!result) return
      if (fillNow && written)
        notify({
          title: result.queued
            ? t('ai.queued', { count: result.queued })
            : t('ai.nothingEmpty', { name: prop.name }),
          description: result.remaining
            ? t('ai.remaining', { count: result.remaining })
            : undefined,
        })
      onClose()
    },
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
  })

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col">
        <DialogHeader title={t('ai.title', { name: prop.name })} />
        <form
          className="contents"
          onSubmit={(event) => {
            event.preventDefault()
            save.mutate()
          }}
        >
          <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
            <FormField label={t('ai.prompt')} help={t('ai.promptHelp')}>
              <Textarea
                autoFocus
                rows={4}
                maxLength={2000}
                value={prompt}
                placeholder={t('ai.placeholder')}
                onChange={(event) => setPrompt(event.target.value)}
              />
            </FormField>
            <div className="grid justify-items-start gap-2.5">
              <Checkbox
                checked={auto && Boolean(written)}
                disabled={!written}
                onCheckedChange={(checked) => setAuto(checked === true)}
                label={t('ai.auto')}
              />
              <Checkbox
                checked={fillNow && Boolean(written)}
                disabled={!written}
                onCheckedChange={(checked) => setFillNow(checked === true)}
                label={t('ai.fillEmpty')}
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {t('property.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Has the model write one property of a row now. */
export function useFillProperty(row: Pick<Row, 'id'> | undefined, prop: Property) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const notify = useToast()
  const client = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/database-rows/{row_id}/fill/{property_id}', {
          params: { path: { row_id: row!.id, property_id: prop.id } },
        }),
      ),
    onSuccess: async ({ filled }) => {
      if (!filled) notify({ title: t('ai.notEnough', { name: prop.name }) })
      await Promise.all([
        invalidateRows(client, database.id),
        client.invalidateQueries({ queryKey: ['databases', 'row', row!.id] }),
      ])
    },
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
  })
}
