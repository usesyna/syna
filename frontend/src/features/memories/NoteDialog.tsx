import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select, Textarea } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { useInvalidateMemory, useWritableProjects } from './api'
import type { MemoryItem } from './api'
import { Markdown } from './Markdown'
import { ItemLevel } from './marks'

interface NoteDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The note to edit; a new note when absent. */
  note?: MemoryItem & { body?: string }
  /** Slug of the project to start in, such as the one the list is filtered on. */
  projectSlug?: string
  onSaved?: (note: MemoryItem) => void
}

/** Write a note, or edit one: a title, Markdown text, and where it lives. */
export function NoteDialog({ open, onOpenChange, note, projectSlug, onSaved }: NoteDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-150 flex-col">
        {open ? (
          <NoteForm
            note={note}
            projectSlug={projectSlug}
            onDone={(saved) => {
              onOpenChange(false)
              onSaved?.(saved)
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function startProject(projects: Project[], slug: string | undefined): Project | undefined {
  return (
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default) ??
    projects[0]
  )
}

function NoteForm({
  note,
  projectSlug,
  onDone,
}: {
  note?: NoteDialogProps['note']
  projectSlug?: string
  onDone: (note: MemoryItem) => void
}) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const notify = useToast()
  const invalidate = useInvalidateMemory()
  const projects = useWritableProjects(workspace)
  const levels = useLevels(workspace.id).data ?? []

  const [title, setTitle] = useState(note?.title ?? '')
  const [body, setBody] = useState(note?.body ?? '')
  const [projectId, setProjectId] = useState<string | undefined>(undefined)
  const [levelRank, setLevelRank] = useState<number | undefined>(undefined)
  const [mode, setMode] = useState<'write' | 'preview'>('write')
  const [showErrors, setShowErrors] = useState(false)

  const project =
    projects.find((item) => item.id === projectId) ?? startProject(projects, projectSlug)
  // The API's default is the level of the project: start there, the safe choice.
  const chosenLevel = levelRank ?? project?.default_level_rank
  const allowed = levels.filter((level) => level.rank <= workspace.clearance_rank)
  const chosen = levels.find((level) => level.rank === chosenLevel)

  const save = useMutation({
    mutationFn: () => {
      const cleanTitle = title.trim() || null
      if (note) {
        return unwrap(
          api.PATCH('/api/v1/memory/items/{item_id}', {
            params: { path: { item_id: note.id } },
            body: { title: cleanTitle, body },
          }),
        )
      }
      return unwrap(
        api.POST('/api/v1/memory/items', {
          body: {
            kind: 'note',
            project_id: project!.id,
            title: cleanTitle,
            body,
            level_rank: isPersonal ? undefined : chosenLevel,
          },
        }),
      )
    },
    onSuccess: async (saved) => {
      await invalidate()
      notify({ title: note ? t('note.updated') : t('note.created') })
      onDone(saved)
    },
  })

  const bodyError = showErrors && !body.trim() ? t('note.bodyRequired') : undefined

  function submit(event?: FormEvent) {
    event?.preventDefault()
    setShowErrors(true)
    if (!body.trim() || (!note && !project)) return
    save.mutate()
  }

  // ⌘↵ saves from anywhere in the form.
  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <form onSubmit={submit} onKeyDown={onKeyDown} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={note ? t('note.editTitle') : t('note.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
        <FormField label={t('note.titleLabel')} optional>
          <Input
            autoFocus
            value={title}
            maxLength={500}
            placeholder={t('note.titlePlaceholder')}
            onChange={(event) => setTitle(event.target.value)}
          />
        </FormField>
        <div className="grid gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <label htmlFor="note-body" className="text-sm font-semibold text-fg">
              {t('note.body')}
            </label>
            <SegmentedControl
              label={t('note.mode')}
              value={mode}
              onValueChange={setMode}
              options={[
                { value: 'write', label: t('note.write') },
                { value: 'preview', label: t('note.preview') },
              ]}
            />
          </div>
          {mode === 'write' ? (
            <Textarea
              id="note-body"
              rows={9}
              value={body}
              aria-invalid={bodyError ? true : undefined}
              aria-describedby="note-body-help"
              placeholder={t('note.bodyPlaceholder')}
              onChange={(event) => setBody(event.target.value)}
              className="min-h-40"
            />
          ) : (
            <div className="min-h-40 rounded-sm border border-border bg-subtle px-3 py-2">
              {body.trim() ? (
                <Markdown>{body}</Markdown>
              ) : (
                <p className="text-fg-subtle">{t('note.nothingToPreview')}</p>
              )}
            </div>
          )}
          <p
            id="note-body-help"
            className={bodyError ? 'text-xs text-danger-text' : 'text-xs text-fg-subtle'}
          >
            {bodyError ?? t('note.bodyHelp')}
          </p>
        </div>

        {note ? null : (
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label={t('note.project')}>
              <Select
                value={project?.id ?? ''}
                onChange={(event) => {
                  setProjectId(event.target.value)
                  setLevelRank(undefined)
                }}
              >
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
            {isPersonal ? null : (
              <FormField label={tCommon('levels.label')}>
                <Select
                  value={chosenLevel ?? ''}
                  onChange={(event) => setLevelRank(Number(event.target.value))}
                >
                  {allowed.map((level) => (
                    <option key={level.id} value={level.rank}>
                      {levelName(level, tCommon)}
                      {level.rank === project?.default_level_rank
                        ? ` ${t('note.projectDefault')}`
                        : ''}
                    </option>
                  ))}
                </Select>
              </FormField>
            )}
          </div>
        )}

        {note || !project ? null : (
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-subtle px-3 py-2 text-sm text-fg-muted">
            {isPersonal ? (
              t('note.whoPersonal')
            ) : (
              <>
                {chosenLevel !== undefined ? <ItemLevel rank={chosenLevel} /> : null}
                <span>
                  {t('note.who', {
                    project: project.name,
                    level: chosen ? levelName(chosen, tCommon) : '',
                  })}
                </span>
              </>
            )}
          </p>
        )}
      </DialogBody>
      <DialogFooter className="items-center">
        <span className="mr-auto hidden items-center gap-1 text-xs text-fg-subtle sm:inline-flex">
          <Kbd>⌘</Kbd>
          <Kbd>↵</Kbd>
          {t('note.shortcut')}
        </span>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={save.isPending}>
          {note ? t('note.saveChanges') : t('note.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
