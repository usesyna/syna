import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { UseQueryResult } from '@tanstack/react-query'
import { useContext, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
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
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { LineBodyContext } from '@/features/settings/lines/context'
import { useToast } from '@/lib/toast'

type SavedTemplate = Schemas['SavedProjectTemplateOut']

export const projectTemplateKeys = {
  saved: ['project-templates', 'saved'] as const,
  ofProject: (projectId: string) => ['project-templates', 'saved', projectId] as const,
  ofWorkspace: (workspaceId: string) =>
    ['project-templates', 'saved', 'workspace', workspaceId] as const,
}

/** The templates saved from a project, deleted ones included: for workspace admins. */
export function useProjectTemplates(projectId: string) {
  return useQuery({
    queryKey: projectTemplateKeys.ofProject(projectId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/project-templates', {
          params: { path: { project_id: projectId } },
        }),
      ),
  })
}

/** Saving the project as a template, and the templates saved from it: for workspace admins. */
export function ProjectTemplatesSection({ project }: { project: Project }) {
  const { t } = useTranslation('projects')
  const [saving, setSaving] = useState(false)
  const saved = useProjectTemplates(project.id)
  // Inside an open line of Settings, the line already names it.
  const named = useContext(LineBodyContext)

  return (
    <section
      aria-labelledby="project-templates-title"
      className={named ? 'grid gap-3' : 'mt-8 grid gap-3 border-t border-border pt-6'}
    >
      <h2
        id="project-templates-title"
        className={named ? 'sr-only' : 'font-display text-xl font-semibold tracking-heading'}
      >
        {t('templates.title')}
      </h2>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-prose text-sm text-fg-muted">{t('templates.help')}</p>
        <Button onClick={() => setSaving(true)}>{t('templates.save')}</Button>
      </div>
      <SavedTemplateList
        workspaceId={project.workspace_id}
        query={saved}
        saving={saving ? project : null}
        onSaved={() => setSaving(false)}
      />
    </section>
  )
}

/** Every template saved in the workspace, deleted ones and those whose project is gone
 * included: the only place the latter are still managed. */
export function WorkspaceTemplatesSection({ workspaceId }: { workspaceId: string }) {
  const { t } = useTranslation('projects')
  const saved = useQuery({
    queryKey: projectTemplateKeys.ofWorkspace(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/project-templates/saved', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
  const projects = useProjects(workspaceId)
  const names = new Map((projects.data ?? []).map((project) => [project.id, project.name]))
  if (saved.isSuccess && !saved.data.length) return null
  return (
    <section
      aria-labelledby="workspace-templates-title"
      className="mt-10 grid gap-3 border-t border-border pt-6"
    >
      <h2
        id="workspace-templates-title"
        className="font-display text-xl font-semibold tracking-heading"
      >
        {t('templates.workspaceTitle')}
      </h2>
      <p className="max-w-prose text-sm text-fg-muted">{t('templates.workspaceHelp')}</p>
      <SavedTemplateList
        workspaceId={workspaceId}
        query={saved}
        source={(template) =>
          template.source_project_id
            ? t('templates.from', {
                project: names.get(template.source_project_id) ?? t('templates.otherProject'),
              })
            : t('templates.sourceGone')
        }
      />
    </section>
  )
}

/** Saved templates, each with what can be done with it, and the form that saves or renames one. */
function SavedTemplateList({
  workspaceId,
  query: saved,
  source,
  saving = null,
  onSaved,
}: {
  workspaceId: string
  query: UseQueryResult<SavedTemplate[]>
  /** Where each template came from, when the list mixes projects. */
  source?: (template: SavedTemplate) => string
  /** The project to save a new template from, while its form is open. */
  saving?: Project | null
  onSaved?: () => void
}) {
  const { t } = useTranslation('projects')
  const queryClient = useQueryClient()
  const notify = useToast()
  const instanceAdmin = useMe().data?.user.is_instance_admin ?? false
  const [renaming, setRenaming] = useState<SavedTemplate | null>(null)
  // Offering a template reaches every workspace of the server: it is confirmed first.
  const [offering, setOffering] = useState<SavedTemplate | null>(null)

  async function refreshLists() {
    await queryClient.invalidateQueries({ queryKey: projectTemplateKeys.saved })
    // The gallery of new projects lists them too.
    void queryClient.invalidateQueries({ queryKey: ['project-templates', workspaceId] })
  }

  const change = useMutation({
    mutationFn: async ({
      template,
      action,
    }: {
      template: SavedTemplate
      action: 'refresh' | 'delete' | 'restore' | 'instance' | 'workspace'
    }) => {
      const path = { params: { path: { template_id: template.id } } }
      if (action === 'refresh') {
        return unwrap(
          api.POST('/api/v1/project-templates/{template_id}/refresh', { ...path, body: {} }),
        )
      }
      if (action === 'delete') {
        return unwrap(api.DELETE('/api/v1/project-templates/{template_id}', path))
      }
      if (action === 'restore') {
        return unwrap(api.POST('/api/v1/project-templates/{template_id}/restore', path))
      }
      return unwrap(
        api.PATCH('/api/v1/project-templates/{template_id}', {
          ...path,
          body: { instance_wide: action === 'instance' },
        }),
      )
    },
    onSuccess: async (template, { action }) => {
      if (action === 'instance') setOffering((open) => (open?.id === template.id ? null : open))
      await refreshLists()
      notify({
        title: t(`templates.done.${action}`, { name: template.name }),
        action:
          action === 'delete'
            ? {
                label: t('templates.undo'),
                onClick: () => change.mutate({ template, action: 'restore' }),
              }
            : undefined,
      })
    },
  })

  // The offer of the template being confirmed, not of another one.
  const offered =
    change.variables?.action === 'instance' && change.variables.template.id === offering?.id
  const editing = renaming ?? saving
  function close() {
    setRenaming(null)
    onSaved?.()
  }

  return (
    <>
      {change.error ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      {saved.isPending ? <Skeleton /> : null}
      {saved.isError ? (
        <LoadError error={saved.error} onRetry={() => void saved.refetch()} />
      ) : null}
      {saved.data?.length ? (
        <ul className="divide-y divide-border rounded-md border border-border bg-surface">
          {saved.data.map((template) => {
            const deleted = template.deleted_at !== null
            const busy = change.isPending && change.variables?.template.id === template.id
            return (
              <li
                key={template.id}
                className="flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-2.5"
              >
                {/* Wide enough to read: the actions go to the next line before it narrows. */}
                <div className="min-w-0 grow basis-96">
                  <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-fg">
                    <span className={deleted ? 'text-fg-subtle line-through' : undefined}>
                      {template.name}
                    </span>
                    {template.instance_wide ? (
                      <Badge tone="info">{t('templates.instanceWide')}</Badge>
                    ) : null}
                    {deleted ? <Badge>{t('templates.deleted')}</Badge> : null}
                  </p>
                  <p className="text-xs text-fg-subtle">
                    {[
                      source?.(template),
                      t(template.include_content ? 'create.withContent' : 'create.structureOnly'),
                      t('templates.pages', { count: template.pages }),
                      t('templates.databases', { count: template.databases }),
                      template.include_content
                        ? t('templates.rows', { count: template.rows })
                        : null,
                      template.automations
                        ? t('templates.automations', { count: template.automations })
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </p>
                  {/* Content never leaves its workspace: elsewhere a template is structure only. */}
                  {template.include_content &&
                  !deleted &&
                  (instanceAdmin || template.instance_wide) ? (
                    <p id={`template-reach-${template.id}`} className="text-xs text-fg-subtle">
                      {t(
                        template.instance_wide
                          ? 'templates.elsewhereStructure'
                          : 'templates.offerStructure',
                      )}
                    </p>
                  ) : null}
                </div>
                <div className="ml-auto flex flex-wrap justify-end gap-1.5">
                  {deleted ? (
                    <Button
                      size="sm"
                      loading={busy}
                      onClick={() => change.mutate({ template, action: 'restore' })}
                    >
                      {t('templates.restore')}
                    </Button>
                  ) : (
                    <>
                      {/* First, as its label changes: the actions after it line up across rows. */}
                      {instanceAdmin || template.instance_wide ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          aria-describedby={
                            template.include_content ? `template-reach-${template.id}` : undefined
                          }
                          onClick={() => {
                            if (template.instance_wide) {
                              change.mutate({ template, action: 'workspace' })
                              return
                            }
                            // A fresh confirmation: not the outcome of an earlier offer.
                            change.reset()
                            setOffering(template)
                          }}
                        >
                          {t(
                            template.instance_wide
                              ? 'templates.keepInWorkspace'
                              : 'templates.offerEverywhere',
                          )}
                        </Button>
                      ) : null}
                      {template.source_project_id ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          onClick={() => change.mutate({ template, action: 'refresh' })}
                        >
                          {t('templates.refresh')}
                        </Button>
                      ) : null}
                      <Button size="sm" variant="ghost" onClick={() => setRenaming(template)}>
                        {t('templates.rename')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => change.mutate({ template, action: 'delete' })}
                      >
                        {t('templates.delete')}
                      </Button>
                    </>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      ) : null}
      <ConfirmDialog
        open={offering !== null}
        onOpenChange={(open) => {
          if (!open) setOffering(null)
        }}
        title={t('templates.offerTitle', { name: offering?.name ?? '' })}
        confirmLabel={t('templates.offerEverywhere')}
        pending={change.isPending && offered}
        error={offered ? change.error : null}
        onConfirm={() => offering && change.mutate({ template: offering, action: 'instance' })}
      >
        <p>{t('templates.offerBody')}</p>
      </ConfirmDialog>
      <Dialog open={editing !== null} onOpenChange={(open) => !open && close()}>
        <DialogContent className="w-130 max-w-[calc(100vw-2rem)]">
          {editing !== null ? (
            <TemplateForm
              project={saving}
              template={renaming}
              onDone={async (template, created) => {
                close()
                await refreshLists()
                notify({
                  title: t(created ? 'templates.done.save' : 'templates.done.rename', {
                    name: template.name,
                  }),
                })
              }}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

/** A new template from the project, or a new name for one. */
function TemplateForm({
  project,
  template,
  onDone,
}: {
  project: Project | null
  template: SavedTemplate | null
  onDone: (template: SavedTemplate, created: boolean) => Promise<void>
}) {
  const { t } = useTranslation('projects')
  const { t: tCommon } = useTranslation()
  const [name, setName] = useState(template?.name ?? project?.name ?? '')
  const [description, setDescription] = useState(template?.description ?? '')
  const [content, setContent] = useState(false)
  // The text and rows of a private project stay in it.
  const closed = project?.visibility === 'private'
  const [automations, setAutomations] = useState(false)
  const [skills, setSkills] = useState(false)
  const [showErrors, setShowErrors] = useState(false)
  const submit = useMutation({
    mutationFn: () =>
      template
        ? unwrap(
            api.PATCH('/api/v1/project-templates/{template_id}', {
              params: { path: { template_id: template.id } },
              body: { name: name.trim(), description: description.trim() },
            }),
          )
        : unwrap(
            api.POST('/api/v1/projects/{project_id}/project-templates', {
              params: { path: { project_id: project?.id ?? '' } },
              body: {
                name: name.trim(),
                description: description.trim(),
                include_content: content && !closed,
                include_automations: automations,
                include_skills: skills && !closed,
              },
            }),
          ),
    onSuccess: (saved) => onDone(saved, template === null),
  })
  const nameError = showErrors && !name.trim() ? t('templates.nameRequired') : undefined

  function save(event: FormEvent) {
    event.preventDefault()
    if (submit.isPending) return
    setShowErrors(true)
    if (name.trim()) submit.mutate()
  }

  return (
    <form onSubmit={save} noValidate>
      <DialogHeader
        title={t(template ? 'templates.renameTitle' : 'templates.saveTitle')}
        closable={!submit.isPending}
      />
      <DialogBody className="space-y-5">
        {template ? null : <DialogDescription>{t('templates.saveLead')}</DialogDescription>}
        {submit.isError ? <FormAlert>{errorMessage(submit.error)}</FormAlert> : null}
        <FormField label={t('templates.name')} error={nameError}>
          <Input
            autoFocus
            value={name}
            maxLength={120}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <FormField label={t('templates.description')}>
          <Textarea
            rows={2}
            value={description}
            maxLength={500}
            onChange={(event) => setDescription(event.target.value)}
          />
        </FormField>
        {template ? null : (
          <fieldset className="grid gap-3">
            <legend className="mb-1.5 text-sm font-semibold text-fg">
              {t('templates.contains')}
            </legend>
            <Checkbox
              className="items-start [&>button]:mt-0.5"
              checked={content && !closed}
              disabled={closed}
              onCheckedChange={(state) => setContent(state === true)}
              label={
                <span className="grid gap-0.5 leading-snug">
                  <span className="text-sm font-semibold text-fg">
                    {t('templates.includeContent')}
                  </span>
                  <span className="text-xs text-fg-subtle">
                    {t(
                      closed
                        ? 'templates.contentPrivate'
                        : content
                          ? 'templates.contentOn'
                          : 'templates.contentOff',
                    )}
                  </span>
                </span>
              }
            />
            <Checkbox
              className="items-start [&>button]:mt-0.5"
              checked={automations}
              onCheckedChange={(state) => setAutomations(state === true)}
              label={
                <span className="grid gap-0.5 leading-snug">
                  <span className="text-sm font-semibold text-fg">
                    {t('templates.includeAutomations')}
                  </span>
                  <span className="text-xs text-fg-subtle">{t('templates.automationsHelp')}</span>
                </span>
              }
            />
            <Checkbox
              className="items-start [&>button]:mt-0.5"
              checked={skills && !closed}
              disabled={closed}
              onCheckedChange={(state) => setSkills(state === true)}
              label={
                <span className="grid gap-0.5 leading-snug">
                  <span className="text-sm font-semibold text-fg">
                    {t('templates.includeSkills')}
                  </span>
                  <span className="text-xs text-fg-subtle">{t('templates.skillsHelp')}</span>
                </span>
              }
            />
          </fieldset>
        )}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" disabled={submit.isPending}>
            {tCommon('ui.cancel')}
          </Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={submit.isPending}>
          {t(template ? 'templates.renameSubmit' : 'templates.saveSubmit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
