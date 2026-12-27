import { useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Archive, Download, MoreHorizontal, Trash2, Undo2 } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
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
import { Input, Select } from '@/components/ui/Input'
import { ExportPanel } from '@/features/exports/ExportPanel'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatBytes, formatDate } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { SettingsPage } from '../SettingsPage'
import {
  RETENTION_DAYS,
  useArchiveProject,
  useMoveToTrash,
  useRestore,
  useTrashSummary,
} from './api'
import type { TrashKind, TrashSummary } from './api'

const summaryKeys = [
  'projects',
  'pages',
  'databases',
  'whiteboards',
  'conversations',
  'files',
  'sources',
  'members',
] as const

export function TrashCounts({ summary }: { summary: TrashSummary }) {
  const { t, i18n } = useTranslation('settings')
  const number = new Intl.NumberFormat(i18n.language)
  return (
    <>
      <ul className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
        {summaryKeys.map((key) => {
          const count = summary[key]
          if (count === null) return null
          return (
            <li key={key} className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold text-fg tabular-nums">{number.format(count)}</span>
              {t(`trash.counts.${key}`, { count })}
              {key === 'files' && count > 0 ? (
                <span className="text-xs text-fg-muted">
                  {formatBytes(summary.file_bytes, i18n.language)}
                </span>
              ) : null}
            </li>
          )
        })}
      </ul>
      <p className="mt-2 text-xs text-fg-subtle">{t('trash.summaryScope')}</p>
    </>
  )
}

function Effects() {
  const { t } = useTranslation('settings')
  return (
    <ul className="grid gap-2 border-t border-border pt-3 text-sm text-fg-muted">
      <li>{t('trash.effects.hidden')}</li>
      <li>{t('trash.effects.paused')}</li>
      <li>{t('trash.effects.purged')}</li>
    </ul>
  )
}

function ExportOffer({
  workspaceId,
  project,
}: {
  workspaceId: string
  project?: { id: string; name: string }
}) {
  const { t } = useTranslation('settings')
  const [expanded, setExpanded] = useState(false)
  const panelId = useId()
  return (
    <div className="grid gap-3 rounded-lg border border-border bg-subtle p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-semibold text-fg">{t('trash.export.title')}</p>
          <p className="mt-1 text-sm text-fg-muted">{t('trash.export.lead')}</p>
        </div>
        <Button
          size="sm"
          aria-expanded={expanded}
          aria-controls={panelId}
          onClick={() => setExpanded(!expanded)}
        >
          <Download aria-hidden />
          {t(expanded ? 'trash.export.close' : 'trash.export.open')}
        </Button>
      </div>
      <div id={panelId} hidden={!expanded}>
        {expanded ? <ExportPanel workspaceId={workspaceId} project={project} /> : null}
      </div>
    </div>
  )
}

function useDeleteForm(kind: TrashKind, id: string, enabled = true) {
  const { t, i18n } = useTranslation('settings')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const notify = useToast()
  const summary = useTrashSummary(kind, id, enabled)
  const restore = useRestore(false, (item) =>
    notify({ title: t('trash.restored', { name: item.name }) }),
  )
  const mutation = useMoveToTrash(
    kind,
    id,
    (item) => {
      navigate(settingsPaths.trash, { replace: true })
      void queryClient.invalidateQueries()
      notify(
        kind === 'workspace'
          ? {
              title: t('wsGeneral.delete.done', { workspace: item.name }),
              action: {
                label: t('wsGeneral.delete.restore'),
                onClick: () =>
                  restore.mutate(item, {
                    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
                  }),
              },
            }
          : {
              title: t('trash.moved', {
                name: item.name,
                date: formatDate(item.purge_at, i18n.language),
              }),
            },
      )
    },
    () => void summary.refetch(),
  )
  const [name, setName] = useState('')
  const [lastConfirmed, setLastConfirmed] = useState(false)
  const [selectedProjectId, setSelectedProjectId] = useState('')
  const defaultOptions = summary.data?.default_project_options
  const newDefaultProjectId =
    defaultOptions?.find((project) => project.id === selectedProjectId)?.id ??
    defaultOptions?.[0]?.id
  const last = summary.data?.last_company_workspace ?? false
  const valid = !!summary.data && name === summary.data.name && (!last || lastConfirmed)
  const error = mutation.error
  let message: string | undefined
  if (error) {
    if (isApiError(error) && error.code === 'trash.last_company_workspace') {
      message = t('trash.lastCompany')
    } else if (isApiError(error) && error.code === 'trash.name_mismatch') {
      message = t('trash.nameMismatch')
    } else if (isApiError(error) && error.code === 'trash.invalid_default_project') {
      message = t('trash.invalidDefaultProject')
    } else {
      message = errorMessage(error)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!valid || mutation.isPending) return
    mutation.mutate({
      name,
      confirm_last_company_workspace: lastConfirmed,
      new_default_project_id: newDefaultProjectId,
    })
  }

  return {
    summary,
    name,
    setName,
    last,
    lastConfirmed,
    setLastConfirmed,
    defaultOptions,
    newDefaultProjectId,
    setSelectedProjectId,
    valid,
    message,
    pending: mutation.isPending,
    submit,
  }
}

function Confirmation({ form }: { form: ReturnType<typeof useDeleteForm> }) {
  const { t } = useTranslation('settings')
  if (!form.summary.data) return null
  return (
    <div className="grid gap-3">
      {form.message ? <FormAlert>{form.message}</FormAlert> : null}
      {form.last ? (
        <div className="grid gap-2 rounded-md bg-warning-soft p-3 text-sm text-warning-text">
          <p className="flex items-start gap-2">
            <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />
            {t('trash.lastCompany')}
          </p>
          <Checkbox
            label={t('trash.confirmLast')}
            className="font-medium"
            checked={form.lastConfirmed}
            onCheckedChange={(checked) => form.setLastConfirmed(checked === true)}
            disabled={form.pending}
          />
        </div>
      ) : null}
      {form.defaultOptions?.length ? (
        <FormField label={t('trash.newDefaultProject')}>
          <Select
            value={form.newDefaultProjectId}
            onChange={(event) => form.setSelectedProjectId(event.target.value)}
            disabled={form.pending}
          >
            {form.defaultOptions.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        </FormField>
      ) : form.defaultOptions ? (
        <p className="text-sm text-fg-muted">{t('trash.freshDefaultProject')}</p>
      ) : null}
      <FormField label={t('trash.typeName', { name: form.summary.data.name })}>
        <Input
          value={form.name}
          onChange={(event) => form.setName(event.target.value)}
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          readOnly={form.pending}
        />
      </FormField>
    </div>
  )
}

function SummaryState({ query }: { query: ReturnType<typeof useTrashSummary> }) {
  if (query.isError) return <LoadError error={query.error} onRetry={query.refetch} />
  if (query.isPending) return <ListLoading rows={2} />
  return <TrashCounts summary={query.data} />
}

export function ProjectMenu({ project, canDelete }: { project: Project; canDelete: boolean }) {
  const { t } = useTranslation('settings')
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const openingDialog = useRef(false)
  const workspace = useCurrentWorkspace()
  const archive = useArchiveProject(workspace.id, project)
  return (
    <>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <IconButton
            ref={trigger}
            label={t('trash.projectMenu')}
            icon={<MoreHorizontal aria-hidden />}
            size="sm"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="end"
          onCloseAutoFocus={(event) => {
            if (openingDialog.current) event.preventDefault()
            openingDialog.current = false
          }}
        >
          <DropdownMenuItem
            onSelect={() => navigate(settingsPaths.project(workspace.slug, project.slug))}
          >
            {t('trash.projectSettings')}
          </DropdownMenuItem>
          {project.is_default ? null : (
            <DropdownMenuItem
              icon={<Archive aria-hidden />}
              disabled={archive.isPending}
              onSelect={() => archive.mutate(!project.archived)}
            >
              {t(project.archived ? 'archive.undo' : 'archive.do')}
            </DropdownMenuItem>
          )}
          {canDelete ? (
            <DropdownMenuItem
              icon={<Trash2 aria-hidden />}
              onSelect={() => {
                openingDialog.current = true
                setOpen(true)
              }}
            >
              {t('trash.deleteProject')}
            </DropdownMenuItem>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {open ? (
        <ProjectTrashDialog
          project={project}
          close={() => setOpen(false)}
          focusTrigger={() => trigger.current?.focus()}
        />
      ) : null}
    </>
  )
}

export function ProjectTrashDialog({
  project,
  close,
  focusTrigger,
}: {
  project: Project
  close: () => void
  focusTrigger: () => void
}) {
  const { t } = useTranslation('settings')
  const form = useDeleteForm('project', project.id)
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !form.pending) close()
      }}
    >
      <DialogContent
        className="w-148"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          focusTrigger()
        }}
      >
        <form onSubmit={form.submit} className="flex max-h-[calc(var(--screen)-2rem)] flex-col">
          <DialogHeader
            title={t('trash.projectTitle', { name: project.name })}
            closable={!form.pending}
          />
          <DialogBody className="min-h-0 overflow-y-auto">
            <DialogDescription>{t('trash.projectLead')}</DialogDescription>
            <h2 className="text-sm font-semibold text-fg">{t('trash.what')}</h2>
            <SummaryState query={form.summary} />
            <Effects />
            <ExportOffer workspaceId={project.workspace_id} project={project} />
            <Confirmation form={form} />
          </DialogBody>
          <DialogFooter className="items-center">
            <span className="mr-auto inline-flex items-center gap-2 text-xs text-fg-muted">
              <Undo2 aria-hidden className="size-4" />
              {t('trash.recoverable')}
            </span>
            <DialogClose asChild>
              <Button variant="ghost" disabled={form.pending}>
                {t('trash.cancel')}
              </Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              loading={form.pending}
              disabled={!form.valid || form.summary.isError}
            >
              {t('trash.move')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Asks before a workspace goes to the trash: what is lost, a copy first, its name typed. */
export function WorkspaceTrashDialog({
  workspace,
  close,
  focusTrigger,
}: {
  workspace: Workspace
  close: () => void
  focusTrigger: () => void
}) {
  const { t } = useTranslation('settings')
  const form = useDeleteForm('workspace', workspace.id)
  const [copying, setCopying] = useState(false)
  const summary = form.summary.data
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !form.pending) close()
      }}
    >
      <DialogContent
        className="w-148"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          focusTrigger()
        }}
      >
        <form onSubmit={form.submit} className="flex max-h-[calc(var(--screen)-2rem)] flex-col">
          <DialogHeader
            title={t('wsGeneral.delete.title', { workspace: workspace.name })}
            closable={!form.pending}
          />
          <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
            <DialogDescription>
              {t('wsGeneral.delete.body', { count: summary?.members ?? 1 })}{' '}
              {t('wsGeneral.delete.also')}
            </DialogDescription>
            <SummaryState query={form.summary} />
            <div className="grid gap-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                <span>{t('wsGeneral.delete.copy')}</span>
                {copying ? null : (
                  <Button size="sm" className="max-sm:h-11" onClick={() => setCopying(true)}>
                    {t('wsGeneral.delete.prepare')}
                  </Button>
                )}
              </div>
              {copying ? <ExportPanel workspaceId={workspace.id} /> : null}
            </div>
            <p className="text-sm">{t('trash.ownerNotice')}</p>
            <Confirmation form={form} />
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button className="max-sm:h-11" disabled={form.pending}>
                {t('page.keep')}
              </Button>
            </DialogClose>
            <Button
              type="submit"
              variant="destructive"
              className="max-sm:h-11"
              loading={form.pending}
              disabled={!form.valid || form.summary.isError}
            >
              {t('wsGeneral.delete.confirm')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function WorkspaceTrashLink() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  if (workspace.role !== 'owner' || workspace.kind === 'personal') return null
  return (
    <section className="mt-12 border-t border-border pt-8" aria-labelledby="workspace-delete">
      <h2 id="workspace-delete" className="font-display text-xl font-semibold tracking-heading">
        {t('trash.workspaceSection')}
      </h2>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-fg-muted">{t('trash.workspaceExplanation')}</p>
        <Button asChild>
          <Link to={settingsPaths.deleteWorkspace(workspace.slug)}>
            <Trash2 aria-hidden />
            {t('trash.deleteWorkspace')}
          </Link>
        </Button>
      </div>
    </section>
  )
}

export function ProjectTrashSection({
  project,
  children,
}: {
  project: Project
  children: ReactNode
}) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const title = useId()
  if (workspace.role !== 'owner') return null
  return (
    <section className="mt-12 border-t border-border pt-8" aria-labelledby={title}>
      <h2 id={title} className="font-display text-xl font-semibold tracking-heading">
        {t('trash.projectSection')}
      </h2>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-fg-muted">{t('trash.projectExplanation')}</p>
        <div className="flex flex-wrap gap-2">
          {children}
          <Button ref={trigger} onClick={() => setOpen(true)}>
            <Trash2 aria-hidden />
            {t('trash.deleteProject')}
          </Button>
        </div>
      </div>
      {open ? (
        <ProjectTrashDialog
          project={project}
          close={() => setOpen(false)}
          focusTrigger={() => trigger.current?.focus()}
        />
      ) : null}
    </section>
  )
}

function Step({ number, title, children }: { number: number; title: string; children: ReactNode }) {
  const id = useId()
  return (
    <section
      aria-labelledby={id}
      className="grid grid-cols-[auto_minmax(0,1fr)] gap-3 border-t border-border pt-5"
    >
      <span
        aria-hidden
        className="grid size-7 place-items-center rounded-full bg-muted text-sm font-semibold text-fg"
      >
        {number}
      </span>
      <div className="grid gap-3">
        <h2 id={id} className="font-display text-lg font-semibold tracking-heading">
          {title}
        </h2>
        {children}
      </div>
    </section>
  )
}

export function DeleteWorkspacePage() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const canDelete = workspace.role === 'owner' && workspace.kind !== 'personal'
  const form = useDeleteForm('workspace', workspace.id, canDelete)
  const [date] = useState(() => new Date(Date.now() + RETENTION_DAYS * 86_400_000))
  if (!canDelete) return <NotFoundPage />
  return (
    <SettingsPage title={t('trash.workspaceTitle', { name: workspace.name })}>
      <form onSubmit={form.submit} className="grid max-w-175 gap-6">
        <div className="flex items-start gap-3 rounded-lg bg-info-soft p-4 text-info-text">
          <Archive aria-hidden className="mt-0.5 size-5 shrink-0" />
          <div>
            <p className="font-semibold">
              {t('trash.reassurance', { date: formatDate(date, i18n.language) })}
            </p>
            <p className="mt-1 text-sm">{t('trash.workspaceLead')}</p>
          </div>
        </div>
        <Step number={1} title={t('trash.what')}>
          <SummaryState query={form.summary} />
          <Effects />
        </Step>
        <Step number={2} title={t('trash.keepCopy')}>
          <ExportOffer workspaceId={workspace.id} />
        </Step>
        <Step number={3} title={t('trash.confirm')}>
          <p className="text-sm text-fg-muted">{t('trash.ownerNotice')}</p>
          <div className="max-w-110">
            <Confirmation form={form} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              variant="primary"
              loading={form.pending}
              disabled={!form.valid || form.summary.isError}
            >
              <Trash2 aria-hidden />
              {t('trash.move')}
            </Button>
            <Button asChild variant="ghost">
              <Link to={settingsPaths.workspace(workspace.slug)}>{t('trash.cancel')}</Link>
            </Button>
          </div>
        </Step>
      </form>
    </SettingsPage>
  )
}
