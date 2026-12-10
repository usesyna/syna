import { ExternalLink, Globe, History } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Level, Project } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { levelName } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Input, Select } from '@/components/ui/Input'
import { usePage } from '@/features/pages/api'
import { IconPicker } from '@/features/pages/IconPicker'
import { PageIcon } from '@/features/pages/PageIcon'
import { useProjectScope } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useProjectSite, usePublishSite, useSitePreview, useUnpublishSite } from './api'
import type { SitePreview, SiteSettings, SiteState } from './api'
import { PublishSiteDialog, useSiteError } from './PublishSiteDialog'

function validSlug(slug: string) {
  return /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)
}

export function ProjectSite() {
  const project = useProjectScope()
  const workspace = useCurrentWorkspace()
  const state = useProjectSite(project?.id)
  const levels = useLevels(workspace.id)
  const [params] = useSearchParams()
  const root = params.get('page')
  const page = usePage(root ?? undefined)
  if (state.isPending || levels.isPending || (root && page.isPending) || !project)
    return <ListLoading />
  if (state.isError) return <LoadError error={state.error} onRetry={state.refetch} />
  if (levels.isError) return <LoadError error={levels.error} onRetry={levels.refetch} />
  return (
    <SiteForm
      key={`${project.id}:${root ?? ''}`}
      project={project}
      state={state.data}
      levels={levels.data.filter((level) => level.rank <= state.data.clearance_rank)}
      initialRoot={root}
      rootRank={page.data?.level_rank}
    />
  )
}

function Section({
  title,
  detail,
  children,
}: {
  title: string
  detail?: string
  children: ReactNode
}) {
  return (
    <section className="grid gap-4 border-b border-border py-6 sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-8">
      <div>
        <h2 className="font-display text-lg font-semibold">{title}</h2>
        {detail && <p className="mt-1 text-sm text-fg-muted">{detail}</p>}
      </div>
      <div className="min-w-0 space-y-4">{children}</div>
    </section>
  )
}

function SiteForm({
  project,
  state,
  levels,
  initialRoot,
  rootRank,
}: {
  project: Project
  state: SiteState
  levels: Level[]
  initialRoot: string | null
  rootRank?: number
}) {
  const { t } = useTranslation('sites')
  const { t: tCommon, i18n } = useTranslation()
  const describeError = useSiteError()
  const [settings, setSettings] = useState<SiteSettings>(() => ({
    ...(state.settings ?? {
      slug: project.slug,
      title: project.name,
      icon: project.icon,
      theme: 'light',
      root_id: null,
      level_rank: levels[0]?.rank ?? project.default_level_rank,
      excluded_ids: [],
    }),
    ...(initialRoot
      ? {
          root_id: initialRoot,
          level_rank: Math.max(rootRank ?? 0, state.settings?.level_rank ?? levels[0]?.rank ?? 0),
        }
      : {}),
  }))
  const [subtree, setSubtree] = useState(Boolean(settings.root_id))
  const [review, setReview] = useState<SitePreview | null>(null)
  const [retire, setRetire] = useState(false)
  const valid = state.can_publish && validSlug(settings.slug) && !!settings.title.trim()
  const preview = useSitePreview(project.id, settings, valid && (!subtree || !!settings.root_id))
  const projectTree = useSitePreview(
    project.id,
    { ...settings, root_id: null, excluded_ids: [] },
    valid && subtree,
  )
  const publish = usePublishSite(project.id)
  const unpublish = useUnpublishSite(project.id)
  const live = !!state.published_at
  const edit = (fields: Partial<SiteSettings>) =>
    setSettings((current) => ({ ...current, ...fields }))
  const depths = new Map<string, number>()
  const level = levels.find((entry) => entry.rank === settings.level_rank)
  const eligibleRoots =
    projectTree.data?.nodes.filter(
      (node) => node.kind === 'doc' || node.kind === 'database' || node.kind === 'html',
    ) ?? []

  return (
    <div className="w-full max-w-225 px-4 pb-8 sm:px-8">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-5">
        <span
          className={cn(
            'inline-flex items-center gap-2 text-sm font-semibold',
            live && 'text-success-text',
          )}
        >
          <span
            aria-hidden
            className={cn('size-2 rounded-full', live ? 'bg-success' : 'bg-border-control')}
          />
          {live ? t('online') : t('offline')}
        </span>
        {live && state.url ? (
          <span className="min-w-0 flex-1 basis-52">
            <CopyField value={state.url} label={t('address')} />
          </span>
        ) : (
          <p className="text-sm text-fg-muted">{t('draftInfo')}</p>
        )}
        {live && state.url ? (
          <Button asChild size="sm" variant="secondary">
            <a href={state.url} target="_blank" rel="noreferrer">
              <ExternalLink aria-hidden />
              {t('open')}
            </a>
          </Button>
        ) : null}
      </div>

      {live ? (
        <Section title={t('views')}>
          <p className="font-display text-3xl font-semibold tabular-nums">
            {new Intl.NumberFormat(i18n.language).format(state.visits)}
          </p>
        </Section>
      ) : null}

      {state.can_publish ? (
        <>
          <Section title={t('content')} detail={t('levelInfo')}>
            <fieldset className="flex flex-wrap gap-x-4 gap-y-2">
              <legend className="mb-2 text-sm font-medium">{t('scope')}</legend>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="site-scope"
                  checked={!subtree}
                  onChange={() => {
                    setSubtree(false)
                    edit({ root_id: null })
                  }}
                />
                {t('project')}
              </label>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="site-scope"
                  checked={subtree}
                  onChange={() => setSubtree(true)}
                />
                {t('subtree')}
              </label>
            </fieldset>
            {subtree && (
              <label className="grid gap-1.5 text-sm font-medium">
                {t('root')}
                <Select
                  value={settings.root_id ?? ''}
                  onChange={(event) => edit({ root_id: event.currentTarget.value || null })}
                >
                  <option value="">{t('choosePage')}</option>
                  {eligibleRoots.map((node) => (
                    <option key={node.id} value={node.id}>
                      {node.title || t('untitled')}
                    </option>
                  ))}
                </Select>
              </label>
            )}
            <label className="grid gap-1.5 text-sm font-medium">
              {t('level')}
              <Select
                value={level?.rank ?? settings.level_rank}
                onChange={(event) => edit({ level_rank: Number(event.currentTarget.value) })}
              >
                {levels.map((entry) => (
                  <option key={entry.rank} value={entry.rank}>
                    {levelName(entry, tCommon)}
                  </option>
                ))}
              </Select>
            </label>
            {preview.isFetching ? <ListLoading /> : null}
            {preview.error ? <FormAlert>{describeError(preview.error)}</FormAlert> : null}
            {preview.data ? (
              <fieldset>
                <legend className="mb-2 text-sm font-medium">{t('reviewTree')}</legend>
                <ol className="max-h-80 divide-y divide-border overflow-auto rounded-md border border-border">
                  {preview.data.nodes.map((node) => {
                    const excluded = settings.excluded_ids?.includes(node.id) ?? false
                    const depth = node.parent_id ? (depths.get(node.parent_id) ?? 0) + 1 : 0
                    depths.set(node.id, depth)
                    return (
                      <li key={node.id}>
                        <label
                          className="flex min-h-9 items-center gap-2 px-3 py-1 text-sm"
                          style={{
                            paddingInlineStart: `calc(var(--space-1) * ${3 + Math.min(depth, 8) * 4})`,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={node.included}
                            disabled={node.id === settings.root_id || (!node.included && !excluded)}
                            onChange={() =>
                              edit({
                                excluded_ids: excluded
                                  ? settings.excluded_ids?.filter((id) => id !== node.id)
                                  : [...(settings.excluded_ids ?? []), node.id],
                              })
                            }
                          />
                          <PageIcon kind={node.kind} icon={node.icon} className="size-4" />
                          <span className="min-w-0 flex-1">{node.title || t('untitled')}</span>
                          <span className="text-xs text-fg-subtle">
                            {node.included
                              ? node.confirmed
                                ? t('included')
                                : t('pending')
                              : t('excluded')}
                          </span>
                        </label>
                      </li>
                    )
                  })}
                </ol>
              </fieldset>
            ) : null}
          </Section>

          <Section title={t('addressAppearance')}>
            <label className="grid gap-1.5 text-sm font-medium">
              {t('address')}
              <span className="flex flex-wrap items-center gap-1.5 text-fg-muted sm:flex-nowrap">
                <span className="min-w-0 break-all">{state.base_url}</span>
                <Input
                  value={settings.slug}
                  onChange={(event) => edit({ slug: event.currentTarget.value })}
                  aria-invalid={!!settings.slug && !validSlug(settings.slug)}
                  maxLength={63}
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </span>
            </label>
            <label className="grid gap-1.5 text-sm font-medium">
              {t('title')}
              <Input
                value={settings.title}
                maxLength={120}
                onChange={(event) => edit({ title: event.currentTarget.value })}
              />
            </label>
            <div className="flex flex-wrap items-end gap-5">
              <div className="grid gap-1.5 text-sm font-medium">
                <span>{t('icon')}</span>
                <IconPicker value={settings.icon ?? null} onChange={(icon) => edit({ icon })}>
                  <Button variant="secondary" aria-label={t('icon')}>
                    {settings.icon || <Globe aria-hidden />}
                  </Button>
                </IconPicker>
              </div>
              <label className="grid gap-1.5 text-sm font-medium">
                {t('theme')}
                <Select
                  value={settings.theme}
                  onChange={(event) =>
                    edit({ theme: event.currentTarget.value === 'dark' ? 'dark' : 'light' })
                  }
                >
                  <option value="light">{t('light')}</option>
                  <option value="dark">{t('dark')}</option>
                </Select>
              </label>
            </div>
          </Section>
        </>
      ) : (
        <p className="py-5 text-sm text-fg-muted">
          {t(project.visibility === 'private' ? 'privateProject' : 'noPermission')}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 py-4">
        {state.can_unpublish ? (
          <Button
            variant="ghost"
            className="text-danger-text"
            onClick={() => {
              unpublish.reset()
              setRetire(true)
            }}
          >
            {t('unpublish')}
          </Button>
        ) : (
          <span />
        )}
        {state.can_publish && (
          <Button
            variant="primary"
            disabled={
              !preview.data?.nodes.some((node) => node.included) || preview.isFetching || !valid
            }
            onClick={async () => {
              publish.reset()
              const refreshed = await preview.refetch()
              if (refreshed.isSuccess && refreshed.data.nodes.some((node) => node.included)) {
                setReview(refreshed.data)
              }
            }}
          >
            <Globe aria-hidden />
            {t('preview')}
          </Button>
        )}
      </div>

      {review && (
        <PublishSiteDialog
          key={review.preview}
          preview={review}
          live={live}
          pending={publish.isPending}
          error={publish.error}
          onClose={() => {
            setReview(null)
            void preview.refetch()
          }}
          onConfirm={() =>
            publish.mutate(
              { settings, preview: review.preview, confirm: true },
              { onSuccess: () => setReview(null) },
            )
          }
        />
      )}
      {retire && (
        <ConfirmDialog
          open
          onOpenChange={setRetire}
          title={t('unpublishTitle', { title: state.settings?.title })}
          confirmLabel={t('unpublish')}
          destructive
          pending={unpublish.isPending}
          error={unpublish.error}
          onConfirm={() => unpublish.mutate(undefined, { onSuccess: () => setRetire(false) })}
        >
          <p>{t('unpublishDescription')}</p>
          <p className="flex items-center gap-2 text-sm">
            <History aria-hidden className="size-4" />
            {t('audit')}
          </p>
        </ConfirmDialog>
      )}
    </div>
  )
}
