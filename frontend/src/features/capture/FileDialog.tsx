import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useMe, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelSelect } from '@/components/LevelSelect'
import { LevelTag } from '@/components/LevelTag'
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
import { Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { pagePaths } from '@/features/pages/paths'
import { canEditIn } from '@/features/pages/roles'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useFileCapture } from './api'
import type { Capture, CaptureFiled } from './api'
import { captureName } from './draft'

interface FileDialogProps {
  capture: Capture | null
  onClose: () => void
}

/** Choose where a capture goes: a project, as a memory note or as a page, and who can read it. */
export function FileDialog({ capture, onClose }: FileDialogProps) {
  return (
    <Dialog open={capture !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-135 flex-col">
        {capture ? <FileForm capture={capture} onClose={onClose} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function FileForm({ capture, onClose }: { capture: Capture; onClose: () => void }) {
  const { t } = useTranslation('capture')
  const { t: tCommon } = useTranslation()
  const navigate = useNavigate()
  const notify = useToast()
  const label = useWorkspaceLabel()
  const current = useCurrentWorkspace()
  const workspaces = useMe().data?.workspaces ?? []
  const [workspaceId, setWorkspaceId] = useState(current.id)
  const [projectId, setProjectId] = useState<string | undefined>()
  const [levelRank, setLevelRank] = useState<number | undefined>()
  const [fileAs, setFileAs] = useState<'note' | 'page'>('note')
  const file = useFileCapture()

  const workspace = workspaces.find((item) => item.id === workspaceId) ?? current
  const personal = workspace.kind === 'personal'
  const projects = useProjects(workspace.id)
  const writable = (projects.data ?? []).filter(canEditIn)
  const project =
    writable.find((item) => item.id === projectId) ??
    writable.find((item) => item.is_default) ??
    writable[0]
  const levels = useLevels(personal ? undefined : workspace.id).data ?? []
  // Start at the level of the project, the safe choice for what is shared with it.
  const rank = levelRank ?? project?.default_level_rank
  const level = levels.find((item) => item.rank === rank)

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!project) return
    file.mutate(
      {
        id: capture.id,
        project_id: project.id,
        file_as: fileAs,
        level_rank: personal ? undefined : rank,
      },
      {
        onSuccess: (filed) => {
          const target = destination(filed)
          notify({
            title: t('filed.title', { project: project.name }),
            action: target
              ? { label: t('filed.open'), onClick: () => void navigate(target) }
              : undefined,
          })
          onClose()
        },
      },
    )
  }

  function destination(filed: CaptureFiled): string | null {
    if (filed.page_id) return pagePaths.page(workspace.slug, project!.slug, filed.page_id)
    if (filed.item_id) return paths.memory(workspace.slug, filed.item_id)
    return null
  }

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col">
      <DialogHeader title={t('file.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <p className="truncate text-sm font-semibold text-fg">{captureName(capture)}</p>
        {file.isError ? <FormAlert>{errorMessage(file.error)}</FormAlert> : null}

        {workspaces.length > 1 ? (
          <FormField label={t('file.workspace')}>
            <Select
              value={workspace.id}
              onChange={(event) => {
                setWorkspaceId(event.target.value)
                setProjectId(undefined)
                setLevelRank(undefined)
              }}
            >
              {workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {label(item)}
                </option>
              ))}
            </Select>
          </FormField>
        ) : null}

        {projects.isPending ? (
          <Skeleton className="w-2/3" />
        ) : writable.length === 0 ? (
          <FormAlert>{t('file.noProject')}</FormAlert>
        ) : (
          <FormField label={t('file.project')}>
            <Select
              value={project?.id ?? ''}
              onChange={(event) => {
                setProjectId(event.target.value)
                setLevelRank(undefined)
              }}
            >
              {writable.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </Select>
          </FormField>
        )}

        <div className="grid gap-1.5">
          <span className="text-sm font-semibold text-fg">{t('file.as')}</span>
          <SegmentedControl
            label={t('file.as')}
            className="justify-self-start"
            value={fileAs}
            onValueChange={setFileAs}
            options={[
              { value: 'note', label: t('file.note') },
              { value: 'page', label: t('file.page') },
            ]}
          />
          <p className="text-xs text-fg-subtle">
            {fileAs === 'note'
              ? t(capture.url ? 'file.noteHelp' : 'file.noteHelpText')
              : t('file.pageHelp')}
          </p>
        </div>

        {personal || !project ? null : (
          <LevelSelect
            levels={levels}
            value={rank}
            onChange={setLevelRank}
            clearance={workspace.clearance_rank}
            projectDefault={project.default_level_rank}
            defaultHint={t('file.projectDefault')}
          />
        )}

        {project ? (
          <p
            aria-live="polite"
            className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-glass-control px-3 py-2 text-sm text-fg-muted"
          >
            {personal ? (
              t('file.whoPersonal')
            ) : (
              <>
                {level ? <LevelTag level={level} /> : null}
                <span>
                  {project.visibility === 'private'
                    ? t('file.whoPrivate', { project: project.name })
                    : t('file.who', { project: project.name })}
                </span>
              </>
            )}
          </p>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={!project} loading={file.isPending}>
          {t('file.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
