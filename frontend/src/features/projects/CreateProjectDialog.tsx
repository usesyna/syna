import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, FileText, Filter, Rows3, Table2, Zap } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useDefaultProject, useLevels } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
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
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { automationKeys } from '@/features/automations/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

type Visibility = Schemas['ProjectVisibility']
type ProjectTemplate = Schemas['ProjectTemplateOut']
type Language = 'en' | 'it'
type PlanKind = 'page' | 'database' | 'view' | 'automation'
export interface PlanItem {
  key: string
  title: string
  kind: PlanKind
  child: boolean
}

const DATABASE = 'database'
const AUTOMATIONS = 'automations'
const planIcons = { page: FileText, database: Table2, view: Rows3, automation: Zap }

/** What creating the project from a template makes, given the parts left out. */
export function creationPlan(template: ProjectTemplate, skip: ReadonlySet<string>): PlanItem[] {
  const items: PlanItem[] = template.pages
    .filter((page, index) => index === 0 || !skip.has(page.id))
    .map((page) => ({ key: `page:${page.id}`, title: page.title, kind: 'page', child: false }))
  const database = template.database
  if (database && !skip.has(DATABASE)) {
    items.push({ key: DATABASE, title: database.title, kind: 'database', child: false })
    database.views.forEach((title, index) =>
      items.push({ key: `view:${index}`, title, kind: 'view', child: true }),
    )
    if (!skip.has(AUTOMATIONS)) {
      database.automations.forEach((title, index) =>
        items.push({ key: `automation:${index}`, title, kind: 'automation', child: true }),
      )
    }
  }
  return items
}

interface CreateProjectDialogProps {
  workspace: Workspace
  /** How the workspace is named in the interface. */
  workspaceLabel: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated?: (projectId: string) => void
}

export function CreateProjectDialog({
  workspace,
  workspaceLabel,
  open,
  onOpenChange,
  onCreated,
}: CreateProjectDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-auto flex-col">
        {open ? (
          <CreateProjectForm
            workspace={workspace}
            workspaceLabel={workspaceLabel}
            onDone={(projectId) => {
              onCreated?.(projectId)
              onOpenChange(false)
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateProjectForm({
  workspace,
  workspaceLabel,
  onDone,
}: {
  workspace: Workspace
  workspaceLabel: string
  onDone: (projectId: string) => void
}) {
  const { t, i18n } = useTranslation('projects')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const notify = useToast()
  const isPersonal = workspace.kind === 'personal'
  const levels = useLevels(workspace.id)
  const general = useDefaultProject(workspace.id)

  const [name, setName] = useState('')
  const [visibility, setVisibility] = useState<Visibility>('workspace')
  const [level, setLevel] = useState<number | null>(null)
  const [showErrors, setShowErrors] = useState(false)
  const [step, setStep] = useState<'gallery' | 'configure'>('gallery')
  const [selection, setSelection] = useState<string | null>(null)
  const [blank, setBlank] = useState(false)
  const [skip, setSkip] = useState<ReadonlySet<string>>(new Set())
  const language: Language = i18n.resolvedLanguage?.startsWith('it') ? 'it' : 'en'
  const templates = useQuery({
    queryKey: ['project-templates', workspace.id, language],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/project-templates', {
          params: { path: { workspace_id: workspace.id }, query: { language } },
        }),
      ),
  })
  const selected = templates.data?.find((item) => item.id === selection) ?? templates.data?.[0]
  const template = blank ? undefined : selected

  // Levels the creator may assign: up to their own clearance.
  const allowed = (levels.data ?? []).filter((item) => item.rank <= workspace.clearance_rank)
  // Start from the level of the General project, the workspace's own default.
  const fallback =
    allowed.find((item) => item.rank === general?.default_level_rank) ?? allowed[0] ?? null
  const chosenLevel = level ?? fallback?.rank ?? null

  const create = useMutation({
    mutationFn: (body: Schemas['ProjectCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/projects', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: async (project) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) })
      if (template) void queryClient.invalidateQueries({ queryKey: automationKeys.all })
      notify({ title: t('create.created', { name: project.name }) })
      onDone(project.id)
      void navigate(paths.project(workspace.slug, project.slug))
    },
  })

  const nameError = showErrors && !name.trim() ? t('create.nameRequired') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim() || chosenLevel === null) return
    create.mutate({
      name: name.trim(),
      visibility: isPersonal ? 'workspace' : visibility,
      default_level_rank: chosenLevel,
      // Facts are used right away until someone asks for review in the project's settings.
      fact_review_mode: 'auto',
      template: template ? { id: template.id, language, skip: [...skip] } : null,
    })
  }

  function toggle(part: string, include: boolean) {
    const next = new Set(skip)
    if (include) next.delete(part)
    else next.add(part)
    setSkip(next)
  }

  if (step === 'gallery') {
    return (
      <div className="flex min-h-0 w-240 max-w-[calc(100vw-2rem)] flex-col">
        <DialogHeader title={t('create.galleryTitle')} />
        <DialogBody className="min-h-0 overflow-y-auto">
          <DialogDescription>{t('create.galleryLead')}</DialogDescription>
          {templates.isPending ? (
            <div aria-busy="true" className="space-y-3 py-3">
              <Skeleton />
              <Skeleton />
            </div>
          ) : null}
          {templates.isError ? (
            <LoadError error={templates.error} onRetry={() => void templates.refetch()} />
          ) : null}
          {selected ? (
            <div className="grid gap-4 md:grid-cols-[16rem_minmax(0,1fr)]">
              <div role="group" aria-label={t('create.templates')} className="space-y-1.5">
                {templates.data?.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    autoFocus={item.id === selected.id}
                    aria-pressed={item.id === selected.id}
                    onClick={() => {
                      setSelection(item.id)
                      setSkip(new Set())
                    }}
                    className="block w-full rounded-md border border-border bg-surface px-3 py-2.5 text-left hover:border-border-strong aria-pressed:border-secondary aria-pressed:bg-secondary-soft"
                  >
                    <span className="block text-sm font-semibold text-fg">{item.name}</span>
                    <span className="mt-0.5 block text-xs text-fg-muted">{item.description}</span>
                  </button>
                ))}
              </div>
              <section aria-labelledby="template-preview" className="min-w-0 space-y-2">
                <h3
                  id="template-preview"
                  className="font-display text-lg font-semibold tracking-heading text-fg"
                >
                  {selected.name}
                </h3>
                <p className="text-sm">{selected.description}</p>
                <h4 className="pt-2 text-sm font-semibold text-fg">{t('create.willCreate')}</h4>
                <CreationPlan items={creationPlan(selected, new Set())} />
              </section>
            </div>
          ) : null}
        </DialogBody>
        <DialogFooter className="items-center">
          {selected ? (
            <p className="mr-auto hidden text-sm text-fg-muted sm:block">
              {t('create.selected')}: <strong className="text-fg">{selected.name}</strong>
            </p>
          ) : null}
          <Button
            variant="ghost"
            onClick={() => {
              setBlank(true)
              setStep('configure')
            }}
          >
            {t('create.blank')}
          </Button>
          <Button
            variant="primary"
            disabled={!selected}
            onClick={() => {
              setBlank(false)
              setStep('configure')
            }}
          >
            {t('create.customize')}
            <ArrowRight aria-hidden />
          </Button>
        </DialogFooter>
      </div>
    )
  }

  const plan = template ? creationPlan(template, skip) : []
  const visibilityLabel = isPersonal
    ? null
    : t(visibility === 'private' ? 'create.planPrivate' : 'create.planWorkspace')
  const levelLabel = allowed.find((item) => item.rank === chosenLevel)

  return (
    <form
      onSubmit={submit}
      noValidate
      className={cn('flex min-h-0 max-w-[calc(100vw-2rem)] flex-col', template ? 'w-240' : 'w-130')}
    >
      <DialogHeader title={t(template ? 'create.customizeTitle' : 'create.title')} />
      <DialogBody
        className={cn(
          'min-h-0 overflow-y-auto',
          template ? 'grid gap-x-8 gap-y-5 md:grid-cols-2' : 'space-y-5',
        )}
      >
        <div className="space-y-5">
          <DialogDescription>
            {template ? t('create.from', { name: template.name }) : t('create.lead')}
          </DialogDescription>
          {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
          <FormField label={t('create.name')} error={nameError}>
            <Input
              autoFocus
              placeholder={t('create.namePlaceholder')}
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={120}
            />
          </FormField>

          {isPersonal ? null : (
            <>
              <ChoiceList<Visibility>
                legend={t('create.visibility')}
                value={visibility}
                onValueChange={setVisibility}
                choices={[
                  {
                    value: 'workspace',
                    label: t('create.workspace', { workspace: workspaceLabel }),
                    description: t('create.workspaceHelp'),
                  },
                  {
                    value: 'private',
                    label: t('create.private'),
                    description: t('create.privateHelp'),
                  },
                ]}
              />
              <FormField label={t('create.level')} help={t('create.levelHelp')}>
                {levels.isPending ? (
                  <Skeleton className="h-(--control-md)" />
                ) : (
                  <Select
                    value={chosenLevel ?? ''}
                    onChange={(event) => setLevel(Number(event.target.value))}
                  >
                    {allowed.map((item) => (
                      <option key={item.id} value={item.rank}>
                        {levelName(item, tCommon)}
                      </option>
                    ))}
                  </Select>
                )}
              </FormField>
            </>
          )}
          {template ? (
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-sm font-semibold text-fg">{t('create.parts')}</legend>
              {template.pages.map((page, index) => (
                <PartChoice
                  key={page.id}
                  label={page.title}
                  detail={t(index === 0 ? 'create.partStart' : 'create.partPage')}
                  checked={index === 0 || !skip.has(page.id)}
                  disabled={index === 0}
                  onChange={(include) => toggle(page.id, include)}
                />
              ))}
              {template.database ? (
                <PartChoice
                  label={template.database.title}
                  detail={t('create.partDatabase')}
                  checked={!skip.has(DATABASE)}
                  onChange={(include) => toggle(DATABASE, include)}
                />
              ) : null}
              {template.database?.automations.length ? (
                <PartChoice
                  label={
                    (template.database.automations.length === 1
                      ? template.database.automations[0]
                      : undefined) ?? t('create.automationsName')
                  }
                  detail={t('create.partAutomations')}
                  checked={!skip.has(DATABASE) && !skip.has(AUTOMATIONS)}
                  disabled={skip.has(DATABASE)}
                  onChange={(include) => toggle(AUTOMATIONS, include)}
                />
              ) : null}
            </fieldset>
          ) : null}
        </div>
        {template ? (
          <section aria-labelledby="creation-plan" className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3
                id="creation-plan"
                className="font-display text-lg font-semibold tracking-heading text-fg"
              >
                {t('create.planTitle')}
              </h3>
              <span className="text-xs text-fg-subtle">
                {[levelLabel ? levelName(levelLabel, tCommon) : null, visibilityLabel]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </div>
            <CreationPlan items={plan} />
            {plan.some((item) => item.kind === 'automation') ? (
              <p className="text-xs text-fg-subtle">{t('create.pausedNote')}</p>
            ) : null}
          </section>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <Button disabled={create.isPending} onClick={() => setStep('gallery')}>
          {t('create.back')}
        </Button>
        <Button
          type="submit"
          variant="primary"
          loading={create.isPending}
          disabled={chosenLevel === null}
        >
          {t('create.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function PartChoice({
  label,
  detail,
  checked,
  disabled,
  onChange,
}: {
  label: string
  detail: string
  checked: boolean
  disabled?: boolean
  onChange: (include: boolean) => void
}) {
  return (
    <Checkbox
      className="flex w-full items-start border-b border-border py-2 last:border-b-0 [&>button]:mt-0.5"
      checked={checked}
      disabled={disabled}
      onCheckedChange={(state) => onChange(state === true)}
      label={
        <span className="grid gap-0.5 leading-snug">
          <span className="text-sm font-semibold text-fg">{label}</span>
          <span className="text-xs text-fg-subtle">{detail}</span>
        </span>
      }
    />
  )
}

function CreationPlan({ items }: { items: PlanItem[] }) {
  const { t } = useTranslation('projects')
  return (
    <ul className="overflow-hidden rounded-md border border-border bg-surface text-sm">
      <li
        aria-hidden
        className="flex justify-between gap-3 border-b border-border bg-subtle px-3 py-2 text-xs font-semibold text-fg-muted"
      >
        <span>{t('create.planItem')}</span>
        <span>{t('create.planType')}</span>
      </li>
      {items.map((item) => {
        const Icon = planIcons[item.kind]
        return (
          <li
            key={item.key}
            className={cn(
              'flex items-center gap-2 border-b border-border px-3 py-2 last:border-b-0',
              item.child ? 'pl-7 text-fg-muted' : 'font-semibold text-fg',
            )}
          >
            {item.kind === 'view' && item.key !== 'view:0' ? (
              <Filter aria-hidden className="size-4 shrink-0 text-fg-subtle" />
            ) : (
              <Icon aria-hidden className="size-4 shrink-0 text-fg-subtle" />
            )}
            <span className="min-w-0 flex-1 break-words">{item.title}</span>
            <span className="shrink-0 text-xs font-normal text-fg-subtle">
              {item.kind === 'automation' ? (
                <span className="sr-only">{t('create.automation')}, </span>
              ) : null}
              {t(`create.kind.${item.kind}`)}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
