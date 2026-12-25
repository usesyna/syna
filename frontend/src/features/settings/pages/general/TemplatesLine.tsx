import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { projectTemplateKeys } from '@/features/projects/ProjectTemplates'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate, formatList } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Line } from '../../lines/Line'
import { Ask, Item, Items, LineFailed, touch, useAccessTo } from '../pieces'

type Template = Schemas['SavedProjectTemplateOut']
type Action =
  | { kind: 'edit'; name: string; description: string }
  | { kind: 'refresh' | 'delete' | 'restore' | 'offer' | 'keep' }

export function TemplatesLine() {
  return useAccessTo('ws.templates') === 'hidden' ? null : <Templates />
}

function change(template: Template, action: Action): Promise<Template> {
  const path = { params: { path: { template_id: template.id } } }
  switch (action.kind) {
    case 'edit':
      return unwrap(
        api.PATCH('/api/v1/project-templates/{template_id}', {
          ...path,
          body: { name: action.name, description: action.description },
        }),
      )
    case 'refresh':
      return unwrap(
        api.POST('/api/v1/project-templates/{template_id}/refresh', { ...path, body: {} }),
      )
    case 'delete':
      return unwrap(api.DELETE('/api/v1/project-templates/{template_id}', path))
    case 'restore':
      return unwrap(api.POST('/api/v1/project-templates/{template_id}/restore', path))
    case 'offer':
    case 'keep':
      return unwrap(
        api.PATCH('/api/v1/project-templates/{template_id}', {
          ...path,
          body: { instance_wide: action.kind === 'offer' },
        }),
      )
  }
}

/** Every template of the workspace, deleted ones and those whose project is gone included. */
function Templates() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const instanceAdmin = useMe().data?.user.is_instance_admin ?? false
  const [editing, setEditing] = useState<string | null>(null)
  const [offering, setOffering] = useState<Template | null>(null)
  const projects = useProjects(workspace.id).data
  const saved = useQuery({
    queryKey: projectTemplateKeys.ofWorkspace(workspace.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/project-templates/saved', {
          params: { path: { workspace_id: workspace.id } },
        }),
      ),
  })
  const sourceOf = (template: Template) =>
    projects?.find((project) => project.id === template.source_project_id)?.name ??
    t('wsGeneral.templates.otherProject')

  const act = useMutation({
    mutationFn: ({ template, action }: { template: Template; action: Action }) =>
      change(template, action),
    onSuccess: async (updated, { template, action }) => {
      setOffering(null)
      if (action.kind === 'delete' || action.kind === 'edit') setEditing(null)
      notify({
        title: t(`wsGeneral.templates.done.${action.kind}`, {
          name: updated.name,
          project: sourceOf(template),
        }),
        action:
          action.kind === 'delete'
            ? {
                label: t('page.undo'),
                onClick: () => act.mutate({ template: updated, action: { kind: 'restore' } }),
              }
            : undefined,
      })
      await queryClient.invalidateQueries({ queryKey: projectTemplateKeys.saved })
      // The gallery of new projects lists them too.
      void queryClient.invalidateQueries({ queryKey: ['project-templates', workspace.id] })
    },
  })

  if (saved.isError) return <LineFailed id="ws.templates" query={saved} />
  const live = saved.data?.filter((template) => template.deleted_at === null) ?? []
  const offerError = act.variables?.action.kind === 'offer' ? act.error : null
  const busyWith = act.isPending ? act.variables?.template.id : undefined

  return (
    <>
      <Line
        id="ws.templates"
        value={
          !saved.data
            ? undefined
            : live.length
              ? formatList(
                  live.map((template) => t('wsGeneral.templates.quoted', { name: template.name })),
                  i18n.language,
                )
              : t('wsGeneral.templates.none')
        }
      >
        <div className="grid gap-3">
          {act.error && !offerError ? <FormAlert>{errorMessage(act.error)}</FormAlert> : null}
          {live.length ? null : (
            <p className="max-w-(--measure) text-fg-muted">{t('wsGeneral.templates.empty')}</p>
          )}
          {saved.data?.length ? (
            <Items>
              {saved.data.map((template) =>
                template.deleted_at !== null ? (
                  <Item
                    key={template.id}
                    title={<span className="text-fg-muted">{template.name}</span>}
                    sub={t('wsGeneral.templates.deletedOn', {
                      date: formatDate(template.deleted_at, i18n.language),
                    })}
                    end={
                      <Button
                        size="sm"
                        className={touch}
                        loading={busyWith === template.id}
                        onClick={() => act.mutate({ template, action: { kind: 'restore' } })}
                      >
                        {t('wsGeneral.templates.restore')}
                      </Button>
                    }
                  />
                ) : editing === template.id ? (
                  <li key={template.id} className="py-3">
                    <EditTemplate
                      template={template}
                      source={template.source_project_id ? sourceOf(template) : null}
                      // Offering reaches every workspace: only who runs the server can.
                      offers={instanceAdmin || template.instance_wide}
                      pending={busyWith === template.id}
                      onAct={(action) => {
                        // A fresh question: not the outcome of an earlier one.
                        act.reset()
                        if (action.kind === 'offer') setOffering(template)
                        else act.mutate({ template, action })
                      }}
                      onClose={() => setEditing(null)}
                    />
                  </li>
                ) : (
                  <Item
                    key={template.id}
                    title={template.name}
                    sub={[
                      template.instance_wide ? t('wsGeneral.templates.everywhere') : null,
                      template.source_project_id
                        ? t('wsGeneral.templates.from', { project: sourceOf(template) })
                        : t('wsGeneral.templates.sourceGone'),
                    ]
                      .filter(Boolean)
                      .join(' ')}
                    end={
                      <Button
                        size="sm"
                        className={touch}
                        aria-label={t('wsGeneral.templates.editNamed', { name: template.name })}
                        onClick={() => setEditing(template.id)}
                      >
                        {t('wsGeneral.templates.edit')}
                      </Button>
                    }
                  />
                ),
              )}
            </Items>
          ) : null}
        </div>
      </Line>
      <Ask
        open={offering !== null}
        onOpenChange={(open) => !open && setOffering(null)}
        title={t('wsGeneral.templates.offerTitle', { name: offering?.name ?? '' })}
        confirmLabel={t('wsGeneral.templates.offerConfirm')}
        pending={act.isPending}
        error={offerError}
        onConfirm={() => offering && act.mutate({ template: offering, action: { kind: 'offer' } })}
      >
        <p>{t('wsGeneral.templates.offerBody')}</p>
      </Ask>
    </>
  )
}

function EditTemplate({
  template,
  source,
  offers,
  pending,
  onAct,
  onClose,
}: {
  template: Template
  /** The name of its project, while it exists. */
  source: string | null
  offers: boolean
  pending: boolean
  onAct: (action: Action) => void
  onClose: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: tProjects } = useTranslation('projects')
  const [name, setName] = useState(template.name)
  const [description, setDescription] = useState(template.description)
  const [checked, setChecked] = useState(false)
  function submit(event: FormEvent) {
    event.preventDefault()
    setChecked(true)
    if (name.trim()) onAct({ kind: 'edit', name: name.trim(), description: description.trim() })
  }
  const holds = [
    tProjects(template.include_content ? 'create.withContent' : 'create.structureOnly'),
    tProjects('templates.pages', { count: template.pages }),
    tProjects('templates.databases', { count: template.databases }),
    template.include_content ? tProjects('templates.rows', { count: template.rows }) : null,
    template.automations
      ? tProjects('templates.automations', { count: template.automations })
      : null,
  ].filter(Boolean)
  return (
    <form noValidate onSubmit={submit} className="grid max-w-110 gap-3">
      <FormField
        label={t('wsGeneral.templates.name')}
        error={checked && !name.trim() ? tProjects('templates.nameRequired') : undefined}
      >
        <Input
          className={touch}
          autoFocus
          value={name}
          maxLength={120}
          autoComplete="off"
          onChange={(event) => setName(event.target.value)}
        />
      </FormField>
      <FormField label={tProjects('templates.description')}>
        <Textarea
          rows={2}
          value={description}
          maxLength={500}
          onChange={(event) => setDescription(event.target.value)}
        />
      </FormField>
      <p className="text-sm text-fg-muted">{holds.join(', ')}</p>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" className={touch} loading={pending}>
          {t('page.save')}
        </Button>
        <Button variant="ghost" className={touch} onClick={onClose}>
          {t('page.close')}
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        {source ? (
          <Button
            size="sm"
            className={touch}
            disabled={pending}
            onClick={() => onAct({ kind: 'refresh' })}
          >
            {t('wsGeneral.templates.refresh', { project: source })}
          </Button>
        ) : null}
        {offers ? (
          <Button
            size="sm"
            className={touch}
            disabled={pending}
            onClick={() => onAct({ kind: template.instance_wide ? 'keep' : 'offer' })}
          >
            {t(template.instance_wide ? 'wsGeneral.templates.keep' : 'wsGeneral.templates.offer')}
          </Button>
        ) : null}
        <Button
          size="sm"
          variant="ghost"
          className="text-danger-text max-[760px]:h-11"
          disabled={pending}
          onClick={() => onAct({ kind: 'delete' })}
        >
          {t('wsGeneral.templates.delete')}
        </Button>
      </div>
    </form>
  )
}
