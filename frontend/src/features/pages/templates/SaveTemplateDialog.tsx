import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Input, Textarea } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { pageTemplateKey } from './TemplateGallery'

export function SaveTemplateDialog({
  page,
  workspaceId,
  personalWorkspace,
  onClose,
}: {
  page: components['schemas']['PageOut']
  workspaceId: string
  personalWorkspace: boolean
  onClose: () => void
}) {
  const { t } = useTranslation('pages')
  const { t: common } = useTranslation()
  const client = useQueryClient()
  const notify = useToast()
  const nameId = useId()
  const descriptionId = useId()
  const [name, setName] = useState(page.title.slice(0, 120))
  const [description, setDescription] = useState('')
  const [shared, setShared] = useState(false)
  const [structureOnly, setStructureOnly] = useState(false)
  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/templates', {
          params: { path: { page_id: page.id } },
          body: { name: name.trim(), description, shared, structure_only: structureOnly },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: pageTemplateKey(workspaceId) })
      notify({ tone: 'success', title: t('templates.saved') })
      onClose()
    },
  })

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !save.isPending) onClose()
      }}
    >
      <DialogContent className="w-132">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim() && !save.isPending) save.mutate()
          }}
        >
          <DialogHeader title={t('templates.save')} />
          <DialogDescription className="px-5 pt-2 text-sm text-fg-muted">
            {t('templates.saveDescription', { title: page.title || t('untitled') })}
          </DialogDescription>
          <fieldset
            disabled={save.isPending}
            className="max-h-[60dvh] min-w-0 space-y-4 overflow-y-auto px-5 py-4 text-sm"
          >
            <div className="space-y-1.5">
              <label className="font-semibold" htmlFor={nameId}>
                {t('templates.name')}
              </label>
              <Input
                id={nameId}
                required
                maxLength={120}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label className="font-semibold" htmlFor={descriptionId}>
                {t('templates.description')}
              </label>
              <Textarea
                id={descriptionId}
                rows={2}
                maxLength={500}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            </div>
            {!personalWorkspace ? (
              <fieldset className="min-w-0 space-y-1.5">
                <legend className="mb-1 font-semibold">{t('templates.who')}</legend>
                {[false, true].map((value) => (
                  <label
                    key={String(value)}
                    className="flex items-start gap-2 rounded-sm border border-border bg-surface p-2"
                  >
                    <input
                      type="radio"
                      name="sharing"
                      checked={shared === value}
                      onChange={() => setShared(value)}
                      className="mt-0.5 size-4 accent-secondary"
                    />
                    <span>
                      <span className="block font-medium">
                        {t(value ? 'templates.shared' : 'templates.private')}
                      </span>
                      <span className="block text-xs text-fg-muted">
                        {t(value ? 'templates.sharedHelp' : 'templates.privateHelp')}
                      </span>
                    </span>
                  </label>
                ))}
              </fieldset>
            ) : null}
            <div className="space-y-1.5">
              <p className="font-semibold">{t('templates.keeps')}</p>
              <div
                role="group"
                aria-label={t('templates.keeps')}
                className="flex flex-wrap gap-1 rounded-sm border border-border bg-subtle p-1"
              >
                {[false, true].map((value) => (
                  <button
                    key={String(value)}
                    type="button"
                    aria-pressed={structureOnly === value}
                    onClick={() => setStructureOnly(value)}
                    className="rounded-xs px-2 py-1 text-xs text-fg-muted aria-pressed:bg-surface aria-pressed:font-semibold aria-pressed:text-fg"
                  >
                    {t(value ? 'templates.structure' : 'templates.content')}
                  </button>
                ))}
              </div>
              <p className="rounded-sm bg-subtle p-2 text-xs text-fg-muted">
                {t('templates.referenceHelp')}
              </p>
            </div>
            {save.isError ? (
              <p role="alert" className="text-danger">
                {t('templates.saveFailed')}
              </p>
            ) : null}
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={save.isPending} onClick={onClose}>
              {common('ui.cancel')}
            </Button>
            <Button
              type="submit"
              variant="primary"
              loading={save.isPending}
              disabled={!name.trim()}
            >
              {t('templates.saveAction')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
