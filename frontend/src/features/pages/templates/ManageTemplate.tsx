import { useMutation, useQueryClient } from '@tanstack/react-query'
import { MoreHorizontal, Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { pageTemplateKey } from './keys'

type Template = Schemas['PageTemplateOut']

/** Rename or delete a saved template, for who made it and the admins of its project. */
export function ManageTemplate({
  template,
  workspaceId,
}: {
  template: Template
  workspaceId: string
}) {
  const { t } = useTranslation('pages')
  const { t: common } = useTranslation()
  const client = useQueryClient()
  const [open, setOpen] = useState<'rename' | 'delete' | null>(null)
  const [name, setName] = useState(template.name)
  const [description, setDescription] = useState(template.description)
  const params = { path: { template_id: template.id } }
  const done = async () => {
    await client.invalidateQueries({ queryKey: pageTemplateKey(workspaceId) })
    setOpen(null)
  }
  const rename = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/api/v1/page-templates/{template_id}', {
          params,
          body: { name: name.trim(), description: description.trim() },
        }),
      ),
    onSuccess: done,
  })
  const remove = useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/page-templates/{template_id}', { params })),
    onSuccess: done,
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    // The form of the gallery is around this one.
    event.stopPropagation()
    if (name.trim() && !rename.isPending) rename.mutate()
  }

  return (
    <>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <IconButton
            size="sm"
            label={t('templates.actions', { name: template.name })}
            icon={<MoreHorizontal aria-hidden />}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={() => setOpen('rename')}>
            {t('templates.rename')}
          </DropdownMenuItem>
          <DropdownMenuItem danger icon={<Trash2 aria-hidden />} onSelect={() => setOpen('delete')}>
            {t('templates.delete')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={open === 'rename'} onOpenChange={(value) => !value && setOpen(null)}>
        <DialogContent className="w-120">
          <form onSubmit={submit}>
            <DialogHeader title={t('templates.renameTitle')} />
            <DialogDescription className="sr-only">{t('templates.renameTitle')}</DialogDescription>
            <DialogBody className="grid gap-4">
              {rename.isError ? <FormAlert>{errorMessage(rename.error)}</FormAlert> : null}
              <FormField label={t('templates.name')}>
                <Input
                  autoFocus
                  required
                  maxLength={120}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </FormField>
              <FormField label={t('templates.description')}>
                <Input
                  maxLength={500}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                />
              </FormField>
            </DialogBody>
            <DialogFooter>
              <DialogClose asChild>
                <Button>{common('ui.cancel')}</Button>
              </DialogClose>
              <Button
                type="submit"
                variant="primary"
                loading={rename.isPending}
                disabled={!name.trim()}
              >
                {t('templates.renameAction')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={open === 'delete'}
        onOpenChange={(value) => !value && setOpen(null)}
        title={t('templates.deleteTitle', { name: template.name })}
        confirmLabel={t('templates.deleteAction')}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => remove.mutate()}
      >
        <p>{t('templates.deleteBody')}</p>
      </ConfirmDialog>
    </>
  )
}
