import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Pencil } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'

export function ProjectRename({ project }: { project: Project }) {
  const { t } = useTranslation('projects')
  const { t: tSettings } = useTranslation('settings')
  const queryClient = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState(project.name)
  const trimmed = name.trim()
  const rename = useMutation({
    mutationFn: (name: string) =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          body: { name },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects(project.workspace_id) })
      setOpen(false)
    },
  })

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (rename.isPending) return
        if (next) {
          setName(project.name)
          rename.reset()
        }
        setOpen(next)
      }}
    >
      <DialogTrigger asChild>
        <IconButton label={t('rename')} icon={<Pencil aria-hidden />} size="sm" />
      </DialogTrigger>
      <DialogContent
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          input.current?.focus()
          input.current?.select()
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (trimmed && trimmed !== project.name && !rename.isPending) rename.mutate(trimmed)
          }}
        >
          <DialogHeader title={t('rename')} closable={!rename.isPending} />
          <DialogBody>
            {rename.isError ? <FormAlert>{errorMessage(rename.error)}</FormAlert> : null}
            <FormField label={tSettings('project.name')}>
              <Input
                ref={input}
                value={name}
                maxLength={120}
                autoComplete="off"
                onChange={(event) => setName(event.target.value)}
                readOnly={rename.isPending}
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button disabled={rename.isPending}>{tSettings('project.cancel')}</Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              disabled={!trimmed || trimmed === project.name}
              loading={rename.isPending}
            >
              {tSettings('project.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
