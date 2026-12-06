import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'

type SavedTemplate = Schemas['SavedProjectTemplateOut']

export const projectTemplateKeys = {
  ofProject: (projectId: string) => ['project-templates', 'saved', projectId] as const,
}

/** Saving the project as a template, and the templates saved from it: for workspace admins. */
export function ProjectTemplatesSection({ project }: { project: Project }) {
  const { t } = useTranslation('projects')
  const queryClient = useQueryClient()
  const notify = useToast()
  const instanceAdmin = useMe().data?.user.is_instance_admin ?? false
  const [editing, setEditing] = useState<SavedTemplate | 'new' | null>(null)
  const saved = useQuery({
    queryKey: projectTemplateKeys.ofProject(project.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/project-templates', {
          params: { path: { project_id: project.id } },
        }),
      ),
  })

  async function refreshLists() {
    await queryClient.invalidateQueries({ queryKey: projectTemplateKeys.ofProject(project.id) })
    // The gallery of new projects lists them too.
    void queryClient.invalidateQueries({ queryKey: ['project-templates', project.workspace_id] })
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

  return (
    <section
      aria-labelledby="project-templates-title"
      className="mt-8 grid gap-3 border-t border-border pt-6"
    >
      <h2
        id="project-templates-title"
        className="font-display text-xl font-semibold tracking-heading"
      >
        {t('templates.title')}
      </h2>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-prose text-sm text-fg-muted">{t('templates.help')}</p>
        <Button onClick={() => setEditing('new')}>{t('templates.save')}</Button>
      </div>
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
                <div className="min-w-0 flex-1">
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
                </div>
                <div className="flex flex-wrap gap-1.5">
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
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => change.mutate({ template, action: 'refresh' })}
                      >
                        {t('templates.refresh')}
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setEditing(template)}>
                        {t('templates.rename')}
                      </Button>
                      {instanceAdmin || template.instance_wide ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          onClick={() =>
                            change.mutate({
                              template,
                              action: template.instance_wide ? 'workspace' : 'instance',
                            })
                          }
                        >
                          {t(
                            template.instance_wide
                              ? 'templates.keepInWorkspace'
                              : 'templates.offerEverywhere',
                          )}
                        </Button>
                      ) : null}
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
      <Dialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="w-130 max-w-[calc(100vw-2rem)]">
          {editing !== null ? (
            <TemplateForm
              project={project}
              template={editing === 'new' ? null : editing}
              onDone={async (template, created) => {
                setEditing(null)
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
    </section>
  )
}

/** A new template from the project, or a new name for one. */
function TemplateForm({
  project,
  template,
  onDone,
}: {
  project: Project
  template: SavedTemplate | null
  onDone: (template: SavedTemplate, created: boolean) => Promise<void>
}) {
  const { t } = useTranslation('projects')
  const [name, setName] = useState(template?.name ?? project.name)
  const [description, setDescription] = useState(template?.description ?? '')
  const [content, setContent] = useState(false)
  // The text and rows of a private project stay in it.
  const closed = project.visibility === 'private'
  const [automations, setAutomations] = useState(false)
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
              params: { path: { project_id: project.id } },
              body: {
                name: name.trim(),
                description: description.trim(),
                include_content: content && !closed,
                include_automations: automations,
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
          </fieldset>
        )}
      </DialogBody>
      <DialogFooter>
        <Button type="submit" variant="primary" loading={submit.isPending}>
          {t(template ? 'templates.renameSubmit' : 'templates.saveSubmit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
