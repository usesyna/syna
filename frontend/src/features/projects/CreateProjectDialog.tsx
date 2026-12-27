import {
  keepPreviousData,
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { ArrowRight, ChevronRight, FileText, Rows3, Table2, Zap } from 'lucide-react'
import { Fragment, useState } from 'react'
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
import { databaseKeys } from '@/features/databases/api'
import { LAYOUT_ICONS } from '@/features/databases/view/layouts'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

type Visibility = Schemas['ProjectVisibility']
type ProjectTemplate = Schemas['ProjectTemplateOut']
type TemplateDatabase = Schemas['ProjectTemplateDatabaseOut']
type PlanFilter = Schemas['ProjectTemplateFilterOut'] | Schemas['ProjectTemplateFilterGroupOut']
type Language = 'en' | 'it'
type PlanKind = 'page' | 'database' | 'view' | 'automation'
export interface PlanItem {
  key: string
  title: string
  kind: PlanKind
  /** How far the item is indented under the one it belongs to. */
  depth: number
  /** The template part the item comes from, for its details. */
  page?: Schemas['ProjectTemplatePageOut']
  view?: Schemas['ProjectTemplateViewOut']
  database?: TemplateDatabase
}

const DATABASE = 'database'
const AUTOMATIONS = 'automations'
const planIcons = { page: FileText, database: Table2, view: Rows3, automation: Zap }
const createKey = (workspaceId: string) => ['projects', 'create', workspaceId]

/** Whether the template was saved from a project rather than built in. */
export const isSaved = (template: ProjectTemplate) => template.scope !== 'built_in'

/** What creating the project from a template makes, given the parts left out. */
export function creationPlan(template: ProjectTemplate, skip: ReadonlySet<string>): PlanItem[] {
  const saved = isSaved(template)
  // Each page, and each database with its views, at its place in the tree.
  const blocks: { position: number; items: PlanItem[] }[] = template.pages
    .filter((page, index) => saved || index === 0 || !skip.has(page.id))
    .map((page) => ({
      position: page.position,
      items: [{ key: `page:${page.id}`, title: page.title, kind: 'page', depth: page.depth, page }],
    }))
  const databases = template.database
    ? skip.has(DATABASE)
      ? []
      : [template.database]
    : template.databases
  databases.forEach((database, place) => {
    // The built-in database keeps its short keys: one per template.
    const prefix = template.database ? '' : `${place}:`
    const items: PlanItem[] = [
      {
        key: template.database ? DATABASE : `database:${place}`,
        title: database.title,
        kind: 'database',
        depth: database.depth,
        database,
      },
    ]
    database.views.forEach((view, index) =>
      items.push({
        key: `view:${prefix}${index}`,
        title: view.name,
        kind: 'view',
        depth: database.depth + 1,
        view,
      }),
    )
    if (!skip.has(AUTOMATIONS)) {
      database.automations.forEach((title, index) =>
        items.push({
          key: `automation:${prefix}${index}`,
          title,
          kind: 'automation',
          depth: database.depth + 1,
        }),
      )
    }
    blocks.push({ position: database.position, items })
  })
  const items = (saved ? blocks.sort((a, b) => a.position - b.position) : blocks).flatMap(
    (block) => block.items,
  )
  if (!skip.has(AUTOMATIONS)) {
    template.automations.forEach((title, index) =>
      items.push({ key: `rule:${index}`, title, kind: 'automation', depth: 0 }),
    )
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
  // While the project is being created the dialog stays open on the choices sent.
  const creating = useIsMutating({ mutationKey: createKey(workspace.id), exact: true }) > 0
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!creating) onOpenChange(next)
      }}
    >
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-auto flex-col"
        onEscapeKeyDown={(event) => creating && event.preventDefault()}
        onInteractOutside={(event) => creating && event.preventDefault()}
      >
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
  // The template picked on leaving the gallery; null once Blank project is chosen.
  const [chosen, setChosen] = useState<ProjectTemplate['id'] | null>(null)
  // The draft last configured: a template id, 'blank', or null before the first.
  const [draft, setDraft] = useState<string | null>(null)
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
    // A change of language keeps the template on screen while its translation loads.
    placeholderData: keepPreviousData,
  })
  const selected = templates.data?.find((item) => item.id === selection) ?? templates.data?.[0]
  const template = chosen ? templates.data?.find((item) => item.id === chosen) : undefined
  // The chosen template is not loaded, as after a failed change of language: nothing is created
  // until its plan is on screen again.
  const planMissing = chosen !== null && !template
  // The plan on screen is the previous language's while the new one loads: it is not what the
  // project would be created with.
  const planStale = chosen !== null && templates.isPlaceholderData

  // Levels the creator may assign: up to their own clearance.
  const allowed = (levels.data ?? []).filter((item) => item.rank <= workspace.clearance_rank)
  // Start from the level of the General project, the workspace's own default.
  const fallback =
    allowed.find((item) => item.rank === general?.default_level_rank) ?? allowed[0] ?? null
  const chosenLevel = level ?? fallback?.rank ?? null

  const create = useMutation({
    mutationKey: createKey(workspace.id),
    mutationFn: (body: Schemas['ProjectCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/projects', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: async (project, body) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) })
      // What was sent decides what to refresh: the form may have changed since.
      const parts = body.template
      if (parts) {
        void queryClient.invalidateQueries({ queryKey: automationKeys.all })
        const sent = templates.data?.find((item) => item.id === parts.id)
        const withDatabase = sent
          ? sent.database
            ? !parts.skip?.includes(DATABASE)
            : sent.databases.length > 0
          : true
        if (withDatabase) {
          void queryClient.invalidateQueries({ queryKey: databaseKeys.list(workspace.id) })
        }
      }
      notify({ title: t('create.created', { name: project.name }) })
      onDone(project.id)
      void navigate(paths.project(workspace.slug, project.slug))
    },
  })

  const nameError = showErrors && !name.trim() ? t('create.nameRequired') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    // A second Enter while the project is being created must not create it twice.
    if (create.isPending || planMissing || planStale) return
    setShowErrors(true)
    if (!name.trim() || chosenLevel === null) return
    create.mutate({
      name: name.trim(),
      visibility: isPersonal ? 'workspace' : visibility,
      default_level_rank: chosenLevel,
      // Facts are used right away until someone asks for review in the project's settings.
      fact_review_mode: 'auto',
      template: chosen ? { id: chosen, language, skip: [...skip] } : null,
    })
  }

  function configure(next: ProjectTemplate['id'] | null) {
    // A new draft starts from its default audience; returning to the same one keeps the choice.
    // A project made from a template starts private: people are added once it is ready.
    if ((next ?? 'blank') !== draft) setVisibility(next ? 'private' : 'workspace')
    setDraft(next ?? 'blank')
    setChosen(next)
    setStep('configure')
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
                {templates.data?.map((item, index, all) => (
                  <Fragment key={item.id}>
                    {isSaved(item) && (index === 0 || !isSaved(all[index - 1]!)) ? (
                      <h3 className="px-1 pt-3 pb-0.5 text-xs font-semibold text-fg-subtle">
                        {t('create.savedTemplates')}
                      </h3>
                    ) : null}
                    <button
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
                      {item.description ? (
                        <span className="mt-0.5 block text-xs text-fg-muted">
                          {item.description}
                        </span>
                      ) : null}
                      {isSaved(item) ? (
                        <span className="mt-0.5 block text-xs text-fg-subtle">
                          <SavedSummary template={item} />
                        </span>
                      ) : null}
                    </button>
                  </Fragment>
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
                <div className="flex flex-wrap items-baseline justify-between gap-2 pt-2">
                  <h4 className="text-sm font-semibold text-fg">{t('create.willCreate')}</h4>
                  <span className="text-xs text-fg-subtle">{t('create.openRow')}</span>
                </div>
                <CreationPlan
                  items={creationPlan(selected, new Set())}
                  expandable
                  withContent={selected.include_content}
                />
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
          <Button variant="ghost" onClick={() => configure(null)}>
            {t('create.blank')}
          </Button>
          <Button
            variant="primary"
            disabled={!selected}
            onClick={() => {
              if (selected) configure(selected.id)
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
      className={cn('flex min-h-0 max-w-[calc(100vw-2rem)] flex-col', chosen ? 'w-240' : 'w-130')}
    >
      <DialogHeader
        title={t(chosen ? 'create.customizeTitle' : 'create.title')}
        closable={!create.isPending}
      />
      <DialogBody
        className={cn(
          'min-h-0 overflow-y-auto',
          chosen ? 'grid gap-x-8 gap-y-5 md:grid-cols-2' : 'space-y-5',
        )}
      >
        {/* The choices sent stay as they are until the project is created. */}
        <div
          className="space-y-5"
          inert={create.isPending}
          aria-busy={create.isPending || undefined}
        >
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
          {template && isSaved(template) ? (
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-sm font-semibold text-fg">{t('create.parts')}</legend>
              <p className="text-sm text-fg-muted">
                {t(template.include_content ? 'create.savedWithContent' : 'create.savedStructure')}
              </p>
              {template.automations.length ? (
                <PartChoice
                  label={t('create.savedAutomationsName')}
                  detail={t('create.savedAutomations', { count: template.automations.length })}
                  checked={!skip.has(AUTOMATIONS)}
                  onChange={(include) => toggle(AUTOMATIONS, include)}
                />
              ) : null}
            </fieldset>
          ) : template ? (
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
        {chosen ? (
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
            {template ? <CreationPlan items={plan} withContent={template.include_content} /> : null}
            {planMissing && templates.isError ? (
              <LoadError error={templates.error} onRetry={() => void templates.refetch()} />
            ) : null}
            {planMissing && !templates.isError ? (
              <div aria-busy="true" className="space-y-3 py-3">
                <Skeleton />
                <Skeleton />
              </div>
            ) : null}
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
          disabled={chosenLevel === null || create.isPending || planMissing || planStale}
        >
          {t('create.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Who a saved template is offered to and what it brings, in one line. */
function SavedSummary({ template }: { template: ProjectTemplate }) {
  const { t } = useTranslation('projects')
  return (
    <>
      {[
        t(template.scope === 'instance' ? 'create.scopeInstance' : 'create.scopeWorkspace'),
        t(template.include_content ? 'create.withContent' : 'create.structureOnly'),
      ].join(' · ')}
    </>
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

function CreationPlan({
  items,
  expandable = false,
  withContent,
}: {
  items: PlanItem[]
  /** Each row opens to show what the item contains. */
  expandable?: boolean
  /** The pages start with the text saved in the template. */
  withContent: boolean
}) {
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
        // A view shows its layout, as in the tabs of the database.
        const Icon = item.view ? LAYOUT_ICONS[item.view.layout] : planIcons[item.kind]
        const row = (
          <>
            <Icon aria-hidden className="size-4 shrink-0 text-fg-subtle" />
            <span className="min-w-0 flex-1 break-words">
              {/* A page whose title waits for its sources to be checked has none yet. */}
              {item.title || t('create.untitled')}
            </span>
            <span className="shrink-0 text-xs font-normal text-fg-subtle">
              {item.kind === 'automation' ? (
                <span className="sr-only">{t('create.automation')}, </span>
              ) : null}
              {t(`create.kind.${item.kind}`)}
            </span>
          </>
        )
        const indent =
          item.kind === 'view' || item.kind === 'automation'
            ? 'text-fg-muted'
            : 'font-semibold text-fg'
        // Each level of the tree moves the row one step in, as views sit under their database.
        const inset = { paddingLeft: `${0.75 + item.depth}rem` }
        return (
          <li key={item.key} className="border-b border-border last:border-b-0">
            {expandable ? (
              <details className="group">
                <summary
                  style={inset}
                  className={cn(
                    'flex cursor-pointer list-none items-center gap-2 px-3 py-2 marker:hidden hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none [&::-webkit-details-marker]:hidden',
                    indent,
                  )}
                >
                  {row}
                  <ChevronRight
                    aria-hidden
                    className="size-3.5 shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) group-open:rotate-90 motion-reduce:transition-none"
                  />
                </summary>
                <div
                  style={{ paddingLeft: `${2.25 + item.depth}rem` }}
                  className="space-y-1 bg-subtle py-2 pr-3 text-xs text-fg-muted"
                >
                  <PlanDetail item={item} withContent={withContent} />
                </div>
              </details>
            ) : (
              <div style={inset} className={cn('flex items-center gap-2 px-3 py-2', indent)}>
                {row}
              </div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** What a part of the template contains, in a few lines. */
function PlanDetail({ item, withContent }: { item: PlanItem; withContent: boolean }) {
  const { t } = useTranslation('projects')
  const { t: tDatabases } = useTranslation('databases')
  const list = (values: string[]) => values.join(', ')
  // A keyword (the person viewing, a relative date) in the reader's language; any other
  // operand as it is written, since that is what the filter matches.
  const operand = (value: string, literal: boolean) =>
    t('create.detail.value', {
      value: literal
        ? value
        : value === 'me'
          ? tDatabases('filter.me')
          : tDatabases(`relative.${value}`, { defaultValue: value }),
    })
  // The condition as the filter builder shows it, with the template's own values: every
  // condition of a group, a nested group in parentheses, and both bounds of a range.
  const condition = (filter: PlanFilter, nested = false): string => {
    if ('join' in filter) {
      const joined = filter.conditions
        .map((item) => condition(item, true))
        .join(` ${tDatabases(`filter.${filter.join}`)} `)
      return nested ? `(${joined})` : joined
    }
    const operands =
      filter.value && filter.end
        ? t('create.detail.range', {
            start: operand(filter.value, filter.literal_value),
            end: operand(filter.end, filter.literal_end),
          })
        : list([
            ...filter.options.map((value) => t('create.detail.value', { value })),
            ...(filter.value ? [operand(filter.value, filter.literal_value)] : []),
          ])
    return [
      filter.field,
      tDatabases(`operators.${filter.operator}`, { defaultValue: filter.operator }),
      operands,
    ]
      .filter(Boolean)
      .join(' ')
  }
  if (item.page) {
    return (
      <p>
        {item.page.sections.length
          ? t('create.detail.sections', { sections: list(item.page.sections) })
          : t(withContent ? 'create.detail.savedText' : 'create.detail.emptyPage')}
      </p>
    )
  }
  if (item.view) {
    const view = item.view
    return (
      <>
        <p>{t('create.detail.layout', { layout: tDatabases(`layouts.${view.layout}`) })}</p>
        {view.group ? <p>{t('create.detail.groupedBy', { field: view.group })}</p> : null}
        {view.date ? <p>{t('create.detail.datedBy', { field: view.date })}</p> : null}
        {view.filter ? (
          <p>{t('create.detail.filter', { condition: condition(view.filter) })}</p>
        ) : null}
      </>
    )
  }
  const database = item.database
  if (item.kind === 'database' && database) {
    return (
      <>
        <p>
          {t('create.detail.fields', { fields: list(database.fields.map((field) => field.name)) })}
        </p>
        {database.fields
          .filter((field) => field.options.length)
          .map((field) => (
            <p key={field.name}>
              {t('create.detail.options', { field: field.name, options: list(field.options) })}
            </p>
          ))}
        <p>
          {/* Built from other content: what it starts with is known once the project is made. */}
          {database.conditional
            ? t('create.detail.conditional')
            : database.rows
              ? t(database.estimate ? 'create.detail.rowsUpTo' : 'create.detail.rows', {
                  count: database.rows,
                })
              : t('create.detail.noRows')}
        </p>
      </>
    )
  }
  return (
    <p>{t(item.key.startsWith('rule:') ? 'create.detail.rule' : 'create.detail.automation')}</p>
  )
}
