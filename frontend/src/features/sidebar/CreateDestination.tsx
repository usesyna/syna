import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { mayDo, useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { WhoMay } from '@/features/settings/WhoMay'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Avatar } from '@/components/ui/Avatar'
import { Input } from '@/components/ui/Input'
import { Check, FileText, Folder, Hash } from 'lucide-react'
import { cn } from '@/lib/cn'
import { CreateChannelDialog } from '@/features/conversations/manage/CreateChannelDialog'
import { useCreatePage } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { canEditIn } from '@/features/pages/roles'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'

export type CreateKind = 'page' | 'channel' | 'project'

export function createWorkspaces(kind: CreateKind, workspaces: Workspace[], projects: Project[]) {
  return workspaces.filter(
    (w) =>
      w.role !== 'guest' &&
      (kind === 'project'
        ? mayDo(w, 'create_projects')
        : (kind !== 'channel' || w.kind === 'company') &&
          projects.some(
            (p) =>
              p.workspace_id === w.id &&
              canEditIn(p) &&
              (kind !== 'page' || p.default_level_rank <= w.clearance_rank),
          )),
  )
}

export function CreateDestination({
  initial,
  workspaces,
  projects,
  userId,
  current,
  onClose,
  onPageCreated,
}: {
  initial: CreateKind
  workspaces: Workspace[]
  projects: Project[]
  userId: string
  current: Workspace
  onClose: () => void
  /** A page was created: the project it went to. */
  onPageCreated?: (projectId: string) => void
}) {
  const { t } = useTranslation('sidebar')
  const navigate = useNavigate()
  const label = useWorkspaceLabel()
  const key = 'syna.create.destination.' + userId
  const [kind, setKind] = useState(initial)
  const [chosen] = useState(() => {
    try {
      return localStorage.getItem(key)?.split('/') ?? []
    } catch {
      return []
    }
  })
  const [confirmed, setConfirmed] = useState(false)
  const [filter, setFilter] = useState('')
  const available = createWorkspaces(kind, workspaces, projects)
  const needle = filter.trim().toLocaleLowerCase()
  const targets = available
    .flatMap((workspace) => {
      const writable = projects.filter((p) => p.workspace_id === workspace.id && canEditIn(p))
      const options =
        kind === 'page'
          ? writable.filter((p) => p.default_level_rank <= workspace.clearance_rank)
          : [undefined]
      return options.map((project) => ({
        workspace,
        project,
        name: project?.name ?? label(workspace),
        id: project?.id ?? workspace.id,
      }))
    })
    .filter((target) =>
      [target.name, label(target.workspace)].some((name) =>
        name.toLocaleLowerCase().includes(needle),
      ),
    )
  const last = targets.find(
    (target) =>
      target.workspace.id === chosen[0] && (!target.project || target.project.id === chosen[1]),
  )
  const ordered = last ? [last, ...targets.filter((target) => target !== last)] : targets
  const [selected, setSelected] = useState('')
  const target =
    ordered.find((row) => row.id === selected) ??
    last ??
    ordered.find((row) => row.workspace.id === current.id) ??
    ordered[0]
  const ws = target?.workspace
  const project =
    target?.project ??
    projects.find((p) => p.workspace_id === ws?.id && p.id === chosen[1] && canEditIn(p))
  const page = useCreatePage(project?.id ?? '')
  const levels = useLevels(ws?.id)
  const level = levels.data?.find((l) => l.rank === project?.default_level_rank)
  const possible = (['page', 'channel', 'project'] as const).filter(
    (k) => createWorkspaces(k, workspaces, projects).length,
  )
  function remember(projectId: string) {
    try {
      localStorage.setItem(key, [ws?.id, projectId].join('/'))
    } catch {
      /* Storage is optional. */
    }
  }
  function confirm() {
    if (!ws) return
    if (kind === 'page') {
      if (!project) return
      page.mutate(
        { title: '', kind: 'doc' },
        {
          onSuccess: (result) => {
            remember(project.id)
            onPageCreated?.(result.project_id)
            onClose()
            void navigate(pagePaths.page(ws.slug, project.slug, result.id), {
              state: { created: true },
            })
          },
        },
      )
    } else {
      setConfirmed(true)
    }
  }
  if (confirmed && ws && kind === 'project')
    return (
      <CreateProjectDialog
        workspace={ws}
        workspaceLabel={label(ws)}
        onCreated={remember}
        open
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
      />
    )
  if (confirmed && ws && kind === 'channel')
    return (
      <CreateChannelDialog
        workspace={ws}
        projectId={project?.id}
        onCreated={remember}
        onClose={onClose}
      />
    )
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !page.isPending) onClose()
      }}
    >
      <DialogContent>
        <DialogHeader title={t('create.title')} />
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (!page.isPending && (kind !== 'page' || level)) confirm()
          }}
        >
          <DialogBody className="grid min-h-0 gap-2">
            <div role="group" aria-label={t('create.kind')} className="flex gap-1">
              {possible.map((k) => {
                const Icon = k === 'page' ? FileText : k === 'project' ? Folder : Hash
                return (
                  <button
                    type="button"
                    key={k}
                    aria-pressed={kind === k}
                    disabled={page.isPending}
                    className="flex items-center gap-1 rounded-sm px-2 py-1 text-sm hover:bg-glass-hover aria-pressed:bg-glass-selected aria-pressed:text-secondary-text"
                    onClick={() => {
                      setKind(k)
                      setSelected('')
                      setFilter('')
                    }}
                  >
                    <Icon aria-hidden className="size-4" />
                    {t(`create.${k}`)}
                  </button>
                )
              })}
            </div>
            <Input
              autoFocus
              type="search"
              aria-label={t('create.filter')}
              placeholder={t(kind === 'page' ? 'create.filterProject' : 'create.filterWorkspace')}
              value={filter}
              disabled={page.isPending}
              onChange={(e) => setFilter(e.target.value)}
            />
            <fieldset className="grid max-h-60 gap-px overflow-y-auto">
              <legend className="sr-only">
                {t(kind === 'page' ? 'create.project' : 'create.workspace')}
              </legend>
              {ordered.map((row) => (
                <label
                  key={row.id}
                  className={cn(
                    'flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-glass-hover has-[:focus-visible]:shadow-focus',
                    row === target && 'bg-glass-selected',
                  )}
                >
                  <input
                    type="radio"
                    className="sr-only"
                    name="destination"
                    checked={row === target}
                    value={row.id}
                    disabled={page.isPending}
                    onChange={() => setSelected(row.id)}
                  />
                  <Avatar
                    name={label(row.workspace)}
                    icon={row.workspace.icon}
                    shape="square"
                    size="xs"
                    decorative
                  />
                  <span className="min-w-0 flex-1 truncate">{row.name}</span>
                  {row.project && (
                    <span className="truncate text-xs text-fg-muted">{label(row.workspace)}</span>
                  )}
                  {row === last && (
                    <span className="text-xs text-fg-muted">{t('create.last')}</span>
                  )}
                  {row === target && <Check aria-hidden className="size-4 text-secondary-text" />}
                </label>
              ))}
              {!ordered.length && <p className="p-2 text-sm">{t('create.noDestinations')}</p>}
            </fieldset>
            {kind === 'project'
              ? workspaces
                  .filter((w) => w.role !== 'guest' && !available.includes(w))
                  .map((w) => (
                    <WhoMay key={w.id} workspace={w} name={label(w)} action="create_projects" />
                  ))
              : null}
            {kind === 'page' && level && (
              <div className="flex items-center gap-2 text-sm text-fg-muted">
                {t('create.level')} <LevelTag level={level} />
              </div>
            )}
            {page.isError && <FormAlert>{errorMessage(page.error)}</FormAlert>}
          </DialogBody>
          <DialogFooter>
            <Button type="button" onClick={onClose} disabled={page.isPending}>
              {t('create.cancel')}
            </Button>
            <Button
              variant="primary"
              disabled={!ws || (kind === 'page' && (!project || !level))}
              loading={page.isPending}
              type="submit"
            >
              {t(kind === 'page' ? 'create.pageAction' : 'create.next')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
