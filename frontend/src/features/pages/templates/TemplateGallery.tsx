import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  Bug,
  Building2,
  CalendarDays,
  Files,
  FileText,
  Layers,
  RefreshCw,
  Signpost,
  Table2,
  Target,
  User,
  Users,
} from 'lucide-react'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Project, Workspace } from '@/api/hooks'
import { useLevels, useProjects } from '@/api/hooks'
import type { components } from '@/api/schema'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { SearchField, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { databaseKeys, invalidateSubpageValues } from '@/features/databases/api'
import { Markdown } from '@/features/memories/Markdown'
import { automationKeys } from '@/features/automations/api'
import { invalidatePages, pageKeys } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { canEditIn } from '@/features/pages/roles'
import { sourcePaths } from '@/features/sources/paths'
import { cn } from '@/lib/cn'
import { DatabasePresetPreview } from './DatabasePresetPreview'
import { ManageTemplate } from './ManageTemplate'
import { SyncedSourceChoice } from './SyncedSourceChoice'
import type { SyncedChoice } from './SyncedSourceChoice'
import type { GalleryKind, GalleryParent } from './galleryContext'
import { pageTemplateKey } from './keys'

export type GalleryRequest = { kind: GalleryKind; project: Project; parent?: GalleryParent }
type Template = components['schemas']['PageTemplateOut']
type Preset = components['schemas']['DatabasePresetOut']
type Language = 'en' | 'it'
const GROUPS = [
  { key: 'built_in', icon: BookOpen },
  { key: 'workspace', icon: Users },
  { key: 'personal', icon: User },
] as const
type Group = 'all' | Template['scope']
const presetIcons: Record<Preset['id'], typeof Table2> = {
  'issue-tracker': Bug,
  'meeting-notes': Users,
  'decisions-log': Signpost,
  crm: Building2,
  'content-calendar': CalendarDays,
  okrs: Target,
}

export function TemplateGallery({
  workspace,
  request,
  onClose,
}: {
  workspace: Workspace
  request: GalleryRequest
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('pages')
  const { t: common } = useTranslation()
  const navigate = useNavigate()
  const client = useQueryClient()
  const source = request.project
  const isDatabase = request.kind === 'database'
  const [language, setLanguage] = useState<Language>(
    i18n.resolvedLanguage?.startsWith('it') ? 'it' : 'en',
  )
  const [selection, setSelection] = useState<string | null>(null)
  const [isBlankPage, setBlankPage] = useState(false)
  const [group, setGroup] = useState<Group>('all')
  const [search, setSearch] = useState('')
  const [destination, setDestination] = useState(request.parent ? 'parent' : source.id)
  const [blankDestination, setBlankDestination] = useState(destination)
  const [examples, setExamples] = useState(false)
  const [followed, setFollowed] = useState<SyncedChoice | null>(null)
  const whereId = useId()
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const templates = useQuery({
    queryKey: [...pageTemplateKey(workspace.id), language],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/page-templates', {
          params: { path: { workspace_id: workspace.id }, query: { language } },
        }),
      ),
    enabled: !isDatabase,
  })
  const presets = useQuery({
    queryKey: ['database-presets', workspace.id, language],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/database-presets', {
          params: { path: { workspace_id: workspace.id }, query: { language } },
        }),
      ),
    enabled: isDatabase,
  })
  const query = isDatabase ? presets : templates
  const filtered = (templates.data ?? []).filter(
    (item) =>
      (group === 'all' || item.scope === group) &&
      `${item.name} ${item.description}`
        .toLocaleLowerCase(language)
        .includes(search.trim().toLocaleLowerCase(language)),
  )
  const template = isBlankPage
    ? undefined
    : (filtered.find((item) => item.id === selection) ?? filtered[0])
  const isSynced = isDatabase && selection === 'synced'
  const preset =
    selection === 'blank' || isSynced
      ? undefined
      : (presets.data?.find((item) => item.id === selection) ?? presets.data?.[0])
  const destinations = (projects.data ?? [source]).filter(canEditIn)
  const allowed = template?.project_id
    ? destinations.filter((project) => project.id === template.project_id)
    : destinations

  function chosenDestination(options: Project[], destination: string) {
    if (
      request.parent &&
      destination === 'parent' &&
      options.some((project) => project.id === source.id)
    ) {
      return { project: source, parent: request.parent }
    }
    const project = options.find((item) => item.id === destination) ?? options[0]
    return project ? { project, parent: undefined } : undefined
  }
  const where = chosenDestination(allowed, isBlankPage ? blankDestination : destination)
  const destinationRank = where?.parent?.level_rank ?? where?.project.default_level_rank
  const levelRank =
    template?.level_rank == null
      ? isSynced && followed
        ? Math.max(followed.level_rank, destinationRank ?? 0)
        : destinationRank
      : Math.max(template.level_rank, destinationRank ?? 0)
  const level =
    workspace.kind !== 'personal' && where
      ? levels.data?.find((item) => item.rank === levelRank)
      : undefined
  const levelId = `${whereId}-level`
  const templateLevel = levels.data?.find((item) => item.rank === template?.level_rank)

  const create = useMutation({
    mutationFn: async () => {
      const target = where
      if (!target) throw new Error()
      const params = { path: { project_id: target.project.id } }
      const parent_id = target.parent?.id ?? null
      if (isDatabase) {
        const page = isSynced
          ? await unwrap(
              api.POST('/api/v1/projects/{project_id}/databases/synced', {
                params: { ...params, query: { language } },
                body: {
                  connection_id: followed!.connection_id,
                  item_types: followed!.item_types,
                  title: followed!.title,
                  parent_id,
                },
              }),
            )
          : preset
            ? await unwrap(
                api.POST('/api/v1/projects/{project_id}/databases/from-preset', {
                  params,
                  body: { preset: preset.id, parent_id, language, example_rows: examples },
                }),
              )
            : await unwrap(
                api.POST('/api/v1/projects/{project_id}/databases', {
                  params,
                  body: { title: '', parent_id },
                }),
              )
        if (preset) void client.invalidateQueries({ queryKey: automationKeys.all })
        client.setQueryData(databaseKeys.detail(page.id), page)
        if (parent_id) void invalidateSubpageValues(client)
        void client.invalidateQueries({ queryKey: databaseKeys.list(workspace.id) })
        return { id: page.id, project: target.project }
      }
      const page = !template
        ? await unwrap(
            api.POST('/api/v1/projects/{project_id}/pages', {
              params,
              body: { title: '', kind: 'doc', parent_id, level_rank: levelRank },
            }),
          )
        : await unwrap(
            api.POST('/api/v1/projects/{project_id}/pages/from-template', {
              params,
              body: { template_id: template.id, parent_id, language },
            }),
          )
      client.setQueryData(pageKeys.page(page.id), page)
      return { id: page.id, project: target.project }
    },
    onSuccess: ({ id, project }) => {
      void invalidatePages(client)
      onClose()
      void navigate(pagePaths.page(workspace.slug, project.slug, id), { state: { created: true } })
    },
  })
  const primary = isDatabase
    ? isSynced
      ? t('templates.createSynced')
      : preset
        ? t('templates.createPreset', { name: preset.name })
        : t('templates.createBlankDatabase')
    : t(isBlankPage ? 'templates.createBlankPage' : 'templates.use')
  const canCreate =
    where &&
    (isBlankPage || (query.isSuccess && (isDatabase || template))) &&
    (!isSynced || followed)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (canCreate && !create.isPending) create.mutate()
  }
  const picker =
    'flex min-h-8 pointer-coarse:min-h-11 w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-fg-muted hover:bg-glass-hover aria-pressed:bg-glass-accent aria-pressed:font-semibold aria-pressed:text-fg'

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !create.isPending) onClose()
      }}
    >
      <DialogContent className="w-272">
        <form onSubmit={submit} className="flex max-h-[calc(var(--screen)-2rem)] flex-col">
          <DialogHeader title={t(isDatabase ? 'templates.newDatabase' : 'templates.newPage')} />
          <DialogDescription className="sr-only">{t('templates.galleryHelp')}</DialogDescription>
          <div className="my-3 min-h-0 flex-1 overflow-auto px-5" inert={create.isPending}>
            {query.isPending ? (
              <div aria-busy="true" className="space-y-3 py-3">
                <Skeleton />
                <Skeleton />
              </div>
            ) : null}
            {query.isError ? <LoadError error={query.error} onRetry={query.refetch} /> : null}
            {query.isSuccess && isDatabase ? (
              <div className="grid gap-4 md:grid-cols-[12rem_minmax(0,1fr)]">
                <nav
                  aria-label={t('templates.newDatabase')}
                  className="flex gap-1 overflow-x-auto pb-2 md:block md:space-y-1 md:border-r md:border-glass-divider md:pr-3 md:pb-0"
                >
                  {presets.data?.map((item) => {
                    const Icon = presetIcons[item.id]
                    return (
                      <button
                        key={item.id}
                        type="button"
                        className={cn(picker, 'w-36 shrink-0 items-start md:w-full')}
                        aria-pressed={preset?.id === item.id}
                        onClick={() => {
                          setSelection(item.id)
                          create.reset()
                        }}
                      >
                        <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
                        <span>
                          <span className="block font-semibold">{item.name}</span>
                          <span className="block text-xs font-normal text-fg-subtle">
                            {item.summary}
                          </span>
                        </span>
                      </button>
                    )
                  })}
                  <button
                    type="button"
                    className={cn(
                      picker,
                      'w-auto shrink-0 md:mt-2 md:w-full md:border-t md:border-glass-divider',
                    )}
                    aria-pressed={selection === 'blank'}
                    onClick={() => {
                      setSelection('blank')
                      create.reset()
                    }}
                  >
                    <Table2 aria-hidden className={iconSm} />
                    {t('templates.blankDatabase')}
                  </button>
                  <button
                    type="button"
                    className={cn(picker, 'w-auto shrink-0 md:w-full')}
                    aria-pressed={isSynced}
                    onClick={() => {
                      setSelection('synced')
                      create.reset()
                    }}
                  >
                    <RefreshCw aria-hidden className={iconSm} />
                    {t('templates.syncedDatabase')}
                  </button>
                </nav>
                {isSynced && where ? (
                  <SyncedSourceChoice
                    key={where.project.id}
                    projectId={where.project.id}
                    sourcesPath={sourcePaths.catalogue(workspace.slug, where.project.slug)}
                    onChange={setFollowed}
                  />
                ) : preset ? (
                  <DatabasePresetPreview
                    preset={preset}
                    examples={examples}
                    onExamplesChange={setExamples}
                  />
                ) : (
                  <p className="rounded-md border border-border bg-surface p-4 text-sm text-fg-muted">
                    {t('templates.blankDatabaseHelp')}
                  </p>
                )}
              </div>
            ) : null}
            {query.isSuccess && !isDatabase ? (
              <div className="grid gap-3 lg:grid-cols-[8rem_minmax(0,1fr)_minmax(0,1fr)]">
                <nav
                  aria-label={t('templates.groups')}
                  className="flex flex-wrap gap-1 lg:block lg:space-y-1 lg:border-r lg:border-glass-divider lg:pr-2"
                >
                  {[{ key: 'all', icon: Layers } as const, ...GROUPS].map(({ key, icon: Icon }) => (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={group === key}
                      className={cn(picker, 'w-auto lg:w-full')}
                      onClick={() => {
                        setGroup(key)
                        create.reset()
                      }}
                    >
                      <Icon aria-hidden className={iconSm} />
                      {t(`templates.group.${key}`, { workspace: workspace.name })}
                    </button>
                  ))}
                </nav>
                <div className="max-h-72 min-w-0 space-y-3 overflow-y-auto p-1 lg:max-h-[66dvh]">
                  <SearchField
                    label={t('templates.search')}
                    placeholder={t('templates.search')}
                    value={search}
                    onValueChange={setSearch}
                  />
                  {filtered.length === 0 ? (
                    <p className="py-2 text-sm text-fg-subtle">{t('templates.empty')}</p>
                  ) : null}
                  {GROUPS.map(({ key }) => {
                    const items = filtered.filter((item) => item.scope === key)
                    if (!items.length) return null
                    return (
                      <section key={key}>
                        <h3 className="mb-1.5 text-xs font-semibold text-fg-muted">
                          {t(`templates.group.${key}`, { workspace: workspace.name })}
                        </h3>
                        <div className="grid gap-2 sm:grid-cols-2">
                          {items.map((item) => (
                            <button
                              key={item.id}
                              type="button"
                              aria-pressed={template?.id === item.id}
                              onClick={() => {
                                setBlankPage(false)
                                setSelection(item.id)
                                create.reset()
                              }}
                              className="min-w-0 rounded-md border border-border bg-surface p-2 text-left hover:border-border-strong aria-pressed:border-secondary aria-pressed:bg-secondary-soft"
                            >
                              <span
                                aria-hidden
                                className="mb-2 flex items-center gap-2 rounded-sm bg-subtle px-2 py-2 text-fg-subtle"
                              >
                                <FileText className="size-4" />
                                <span className="h-1 w-2/3 rounded-full bg-border-strong" />
                              </span>
                              <span className="block text-sm font-semibold break-words">
                                {item.name}
                              </span>
                              <span className="mt-0.5 block text-xs text-fg-muted break-words">
                                {item.description}
                              </span>
                            </button>
                          ))}
                        </div>
                      </section>
                    )
                  })}
                </div>
                {isBlankPage ? (
                  <section className="lg:border-l lg:border-glass-divider lg:bg-glass-hover lg:p-3">
                    <h3 className="font-display text-lg font-semibold tracking-heading">
                      {t('templates.blankPage')}
                    </h3>
                  </section>
                ) : template ? (
                  <section
                    className="min-w-0 space-y-2 lg:max-h-[66dvh] lg:overflow-y-auto lg:border-l lg:border-glass-divider lg:bg-glass-hover lg:p-3"
                    aria-label={t('templates.preview')}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="font-display text-lg font-semibold tracking-heading break-words">
                        {template.name}
                      </h3>
                      {template.scope === 'built_in' ? (
                        <LanguageSelect language={language} onChange={setLanguage} />
                      ) : (
                        <span className="flex items-center gap-1">
                          {templateLevel ? <LevelTag level={templateLevel} /> : null}
                          {template.can_manage ? (
                            <ManageTemplate
                              key={template.id}
                              template={template}
                              workspaceId={workspace.id}
                            />
                          ) : null}
                        </span>
                      )}
                    </div>
                    <div className="rounded-md border border-border bg-surface p-4">
                      {template.preview ? (
                        <Markdown className="text-sm">{template.preview}</Markdown>
                      ) : (
                        <p className="text-sm text-fg-muted">{t('templates.emptyPreview')}</p>
                      )}
                    </div>
                    <p className="flex items-start gap-1.5 text-xs text-fg-muted">
                      <Files aria-hidden className="size-4 shrink-0" />
                      {t(
                        template.scope === 'built_in'
                          ? 'templates.starterHelp'
                          : template.project_id
                            ? 'templates.savedHelp'
                            : 'templates.savedAnywhere',
                      )}
                    </p>
                  </section>
                ) : null}
              </div>
            ) : null}
            {create.isError ? (
              <p
                role="alert"
                className="mt-3 rounded-sm border border-danger bg-surface p-2 text-sm text-danger"
              >
                {t('templates.createFailed')}
              </p>
            ) : null}
          </div>
          <DialogFooter className="items-center">
            <div className="mr-auto flex max-w-full flex-wrap items-center gap-2 text-sm">
              <label htmlFor={whereId} className="text-fg-muted">
                {t('templates.createIn')}
              </label>
              {where ? (
                <Select
                  id={whereId}
                  aria-describedby={level ? levelId : undefined}
                  disabled={create.isPending}
                  value={where.parent ? 'parent' : where.project.id}
                  onChange={(event) => {
                    if (isBlankPage) setBlankDestination(event.target.value)
                    else setDestination(event.target.value)
                    create.reset()
                  }}
                  className="min-w-0 max-w-56"
                >
                  {request.parent && allowed.some((project) => project.id === source.id) ? (
                    <option value="parent">{request.parent.title || t('untitled')}</option>
                  ) : null}
                  {allowed.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                </Select>
              ) : (
                <span className="text-fg-subtle">{t('templates.noDestination')}</span>
              )}
              {level ? (
                <span id={levelId}>
                  <LevelTag level={level} />
                </span>
              ) : null}
              {isDatabase ? (
                <LanguageSelect
                  language={language}
                  onChange={setLanguage}
                  disabled={create.isPending}
                />
              ) : null}
            </div>
            {isDatabase ? (
              <Button type="button" variant="ghost" disabled={create.isPending} onClick={onClose}>
                {common('ui.cancel')}
              </Button>
            ) : (
              <Button
                type="button"
                variant="ghost"
                aria-pressed={isBlankPage}
                disabled={create.isPending}
                onClick={() => {
                  setBlankPage(!isBlankPage)
                  create.reset()
                }}
              >
                {t('templates.blankPage')}
              </Button>
            )}
            <Button
              type="submit"
              variant="primary"
              loading={create.isPending}
              disabled={!canCreate}
            >
              {primary}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function LanguageSelect({
  language,
  onChange,
  disabled,
}: {
  language: Language
  onChange: (language: Language) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('pages')
  return (
    <div
      role="group"
      aria-label={t('templates.language')}
      className="inline-flex rounded-sm border border-border bg-subtle p-0.5"
    >
      {(['it', 'en'] as const).map((item) => (
        <button
          key={item}
          type="button"
          lang={item}
          disabled={disabled}
          aria-pressed={language === item}
          onClick={() => onChange(item)}
          className="rounded-xs px-1.5 py-1 text-xs text-fg-muted aria-pressed:bg-surface aria-pressed:font-semibold aria-pressed:text-fg"
        >
          {t(`templates.languages.${item}`)}
        </button>
      ))}
    </div>
  )
}
