import { BookText, Copy, Ellipsis, FileArchive, Plug, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { MoveAudience } from '@/components/AudienceGain'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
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
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, SearchField, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEditIn } from '@/features/pages/roles'
import { shortDate } from '@/features/pages/time'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import type { SkillSummary } from './api'
import { useCreateSkill, useDuplicateSkill, useSkills, useTrashSkill } from './api'
import { ApproveSkills } from './ApproveSkills'
import { ImportZipDialog } from './ImportZipDialog'
import { ProjectSkillsRefused, refused, StateMark, useProgress, useSkillError } from './parts'
import { skillPaths } from './paths'

type Filter = 'all' | 'review' | 'drafts'

function matches(skill: SkillSummary, filter: Filter): boolean {
  if (filter === 'review') return skill.open_proposal?.state === 'in_review'
  if (filter === 'drafts') {
    return skill.open_proposal?.state === 'changes_requested' || skill.has_unproposed_changes
  }
  return true
}

/** `p/:project/skills`: the skills of a project, their state, and a new one. */
export function SkillsPage() {
  const { t } = useTranslation('skills')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  useScopedTitle(t('title'))
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [creating, setCreating] = useState(false)
  const [importing, setImporting] = useState(false)
  const search = useRef<HTMLInputElement>(null)
  const skills = useSkills(project.id, query.trim())
  const editor = canEditIn(project)

  // "/" goes to the search, "c" starts a skill: the keys the list advertises.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [contenteditable=true], [role=dialog]')) return
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (event.key === '/') {
        event.preventDefault()
        search.current?.focus()
      } else if (event.key === 'c' && editor) {
        event.preventDefault()
        setCreating(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [editor])

  if (refused(skills.error)) return <ProjectSkillsRefused />
  const all = skills.data ?? []
  const shown = all.filter((skill) => matches(skill, filter))
  const searching = query.trim() !== ''
  const empty = !skills.isPending && !skills.isError && all.length === 0 && !searching

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-260">
        <SkillsHeader
          workspace={workspace}
          project={project}
          approve={
            isAdminRole(project.role) ? (
              <ApproveSkills
                skills={all}
                href={(id) => skillPaths.review(workspace.slug, project.slug, id)}
              />
            ) : null
          }
          onCreate={editor ? () => setCreating(true) : undefined}
          onImport={editor && !empty ? () => setImporting(true) : undefined}
        />
        {empty ? (
          <FirstSkill
            canCreate={editor}
            onCreate={() => setCreating(true)}
            onImport={() => setImporting(true)}
          />
        ) : (
          <>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              <SearchField
                ref={search}
                value={query}
                onValueChange={setQuery}
                label={t('list.search')}
                placeholder={t('list.search')}
                shortcut="/"
                className="min-w-0 flex-1 basis-64 sm:max-w-90"
              />
              <SegmentedControl
                label={t('list.filter')}
                value={filter}
                onValueChange={setFilter}
                options={(['all', 'review', 'drafts'] as const).map((value) => ({
                  value,
                  label: (
                    <>
                      {t(`list.filters.${value}`)}
                      <span className="ml-1 text-fg-subtle tabular-nums">
                        {all.filter((skill) => matches(skill, value)).length}
                      </span>
                    </>
                  ),
                }))}
              />
            </div>
            {skills.isPending ? (
              <ListSkeleton />
            ) : skills.isError ? (
              <LoadError error={skills.error} onRetry={skills.refetch} className="px-0" />
            ) : shown.length === 0 ? (
              <div className="mt-8">
                <EmptyState
                  title={
                    searching ? t('list.noMatch', { query: query.trim() }) : t('list.noneHere')
                  }
                  description={searching ? t('list.noMatchBody') : t('list.noneHereBody')}
                  actions={
                    <Button
                      onClick={() => {
                        setQuery('')
                        setFilter('all')
                      }}
                    >
                      {t('list.showAll')}
                    </Button>
                  }
                />
              </div>
            ) : (
              <SkillRows workspace={workspace} project={project} skills={shown} />
            )}
          </>
        )}
      </div>
      {editor ? (
        <>
          <CreateSkillDialog
            open={creating}
            onOpenChange={setCreating}
            workspace={workspace}
            project={project}
          />
          <ImportZipDialog
            open={importing}
            onOpenChange={setImporting}
            workspace={workspace}
            project={project}
          />
        </>
      ) : null}
    </div>
  )
}

function SkillsHeader({
  workspace,
  project,
  approve,
  onCreate,
  onImport,
}: {
  workspace: Workspace
  project: Project
  approve: ReactNode
  onCreate?: () => void
  onImport?: () => void
}) {
  const { t } = useTranslation('skills')
  const levels = useLevels(workspace.kind === 'personal' ? undefined : workspace.id)
  const level = levels.data?.find((item) => item.rank === project.default_level_rank)
  return (
    <header className="flex flex-wrap items-start gap-x-6 gap-y-4">
      <div className="min-w-0 flex-1 basis-96">
        <h2 className="font-display text-xl leading-snug font-semibold tracking-heading">
          {t('title')}
        </h2>
        <p className="mt-1 max-w-(--measure) text-fg-muted">{t('list.lead')}</p>
        <p className="mt-2 max-w-(--measure) text-sm leading-relaxed text-fg-subtle">
          {level ? (
            <>
              {t('list.audienceLevel')} <LevelTag level={level} className="align-middle" />
              {t('list.audienceLeave')}
            </>
          ) : (
            t('list.audience')
          )}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="ghost">
          <Link to={skillPaths.agents(workspace.slug, project.slug)}>
            <Plug aria-hidden />
            {t('list.useInAgents')}
          </Link>
        </Button>
        {approve}
        {onImport ? (
          <Button onClick={onImport}>
            <FileArchive aria-hidden />
            {t('import.action')}
          </Button>
        ) : null}
        {onCreate ? (
          <Button variant="primary" onClick={onCreate}>
            <Plus aria-hidden />
            {t('list.new')}
          </Button>
        ) : null}
      </div>
    </header>
  )
}

function FirstSkill({
  canCreate,
  onCreate,
  onImport,
}: {
  canCreate: boolean
  onCreate: () => void
  onImport: () => void
}) {
  const { t } = useTranslation('skills')
  return (
    <section aria-labelledby="first-skill" className="mt-10 max-w-140">
      <h3
        id="first-skill"
        className="font-display text-xl leading-tight font-semibold tracking-heading"
      >
        {t('empty.title')}
      </h3>
      <p className="mt-2 text-sm text-fg-muted">{t('empty.body')}</p>
      <ol className="mt-5 grid gap-3 text-sm">
        {(['write', 'approve', 'arrive'] as const).map((step, index) => (
          <li key={step} className="flex gap-3">
            <span
              aria-hidden
              className="grid size-6 shrink-0 place-items-center rounded-full bg-muted text-xs font-semibold text-fg-muted tabular-nums"
            >
              {index + 1}
            </span>
            <span>
              <span className="font-semibold text-fg">{t(`empty.steps.${step}.title`)}</span>{' '}
              <span className="text-fg-muted">{t(`empty.steps.${step}.body`)}</span>
            </span>
          </li>
        ))}
      </ol>
      {canCreate ? (
        <div className="mt-6 flex flex-wrap gap-2">
          <Button variant="primary" onClick={onCreate}>
            <Plus aria-hidden />
            {t('empty.action')}
          </Button>
          <Button onClick={onImport}>
            <FileArchive aria-hidden />
            {t('import.action')}
          </Button>
        </div>
      ) : (
        <p className="mt-6 text-sm text-fg-subtle">{t('empty.reader')}</p>
      )}
    </section>
  )
}

function ListSkeleton() {
  const { t } = useTranslation('skills')
  return (
    <div aria-busy className="mt-4 grid gap-px border-t border-border">
      <span className="sr-only">{t('list.loading')}</span>
      {[0, 1, 2].map((row) => (
        <div key={row} className="grid gap-2 border-b border-border py-4">
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-3 w-3/4" />
        </div>
      ))}
    </div>
  )
}

function SkillRows({
  workspace,
  project,
  skills,
}: {
  workspace: Workspace
  project: Project
  skills: SkillSummary[]
}) {
  const { t, i18n } = useTranslation('skills')
  const progress = useProgress()
  const language = i18n.resolvedLanguage ?? 'en'
  const [duplicating, setDuplicating] = useState<SkillSummary | null>(null)
  const trash = useTrashSkill()
  const toast = useToast()
  const skillError = useSkillError()
  const editor = canEditIn(project)
  const columns = 'sm:grid-cols-[minmax(0,1fr)_7rem_11rem_5.5rem_2rem] sm:items-center sm:gap-x-4'

  return (
    <>
      <div
        aria-hidden
        className={`mt-4 hidden border-b border-border pb-2 text-xs font-semibold text-fg-subtle sm:grid ${columns}`}
      >
        <span>{t('list.columns.skill')}</span>
        <span>{t('list.columns.published')}</span>
        <span>{t('list.columns.progress')}</span>
        <span>{t('list.columns.updated')}</span>
        <span />
      </div>
      <ul aria-label={t('title')} className="max-sm:mt-4 max-sm:border-t max-sm:border-border">
        {skills.map((skill) => {
          const next = progress(skill)
          return (
            <li
              key={skill.id}
              className={`group relative grid gap-1 border-b border-border py-3.5 pr-10 sm:pr-0 ${columns}`}
            >
              <div className="min-w-0">
                <Link
                  to={skillPaths.skill(workspace.slug, project.slug, skill.id)}
                  className="flex min-w-0 items-center gap-2 font-semibold text-fg after:absolute after:inset-0 focus-visible:outline-none [&:focus-visible]:underline"
                >
                  <BookText aria-hidden className={`${iconSm} shrink-0 text-fg-subtle`} />
                  <span className="truncate">{skill.name}</span>
                </Link>
                <p className="mt-0.5 truncate text-sm text-fg-muted">
                  {skill.description || (
                    <span className="text-fg-subtle">{t('list.noDescription')}</span>
                  )}
                </p>
              </div>
              <div className="text-sm max-sm:inline-flex max-sm:gap-2">
                {skill.suspended ? (
                  <StateMark tone="changes">{t('state.suspended')}</StateMark>
                ) : skill.published_number ? (
                  <>
                    <StateMark tone="published" className="font-semibold">
                      {t('state.version', { number: skill.published_number })}
                    </StateMark>
                    {skill.published_at ? (
                      <span className="block text-xs text-fg-subtle max-sm:inline">
                        {shortDate(skill.published_at, language)}
                      </span>
                    ) : null}
                  </>
                ) : (
                  <span className="text-fg-subtle">{t('state.neverPublished')}</span>
                )}
              </div>
              <div className="min-w-0 text-sm">
                <StateMark
                  tone={next.tone}
                  className={next.tone === 'changes' ? 'text-danger-text' : undefined}
                >
                  {next.label}
                </StateMark>
                {next.detail ? (
                  <span className="block truncate text-xs text-fg-subtle">{next.detail}</span>
                ) : null}
              </div>
              <span className="text-sm text-fg-subtle tabular-nums max-sm:hidden">
                {shortDate(skill.updated_at, language)}
              </span>
              {editor ? (
                <div className="absolute top-3 right-0 sm:static">
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <IconButton
                        variant="ghost"
                        size="sm"
                        className="relative"
                        label={t('list.more', { name: skill.name })}
                        icon={<Ellipsis aria-hidden />}
                      />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem
                        icon={<Copy aria-hidden />}
                        onSelect={() => setDuplicating(skill)}
                      >
                        {t('duplicate.action')}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        danger
                        icon={<Trash2 aria-hidden />}
                        onSelect={() =>
                          trash.mutate(skill.id, {
                            onSuccess: () =>
                              toast({ title: t('list.trashed', { name: skill.name }) }),
                            onError: (error) => toast({ tone: 'error', title: skillError(error) }),
                          })
                        }
                      >
                        {t('list.trash')}
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              ) : (
                <span className="max-sm:hidden" />
              )}
            </li>
          )
        })}
      </ul>
      {duplicating ? (
        <DuplicateDialog
          skill={duplicating}
          workspace={workspace}
          project={project}
          onClose={() => setDuplicating(null)}
        />
      ) : null}
    </>
  )
}

function CreateSkillDialog({
  open,
  onOpenChange,
  workspace,
  project,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspace: Workspace
  project: Project
}) {
  const { t } = useTranslation('skills')
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [missing, setMissing] = useState(false)
  const create = useCreateSkill(project.id)
  const skillError = useSkillError()
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (!next) {
          setName('')
          setMissing(false)
          create.reset()
        }
      }}
    >
      <DialogContent>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!name.trim()) {
              setMissing(true)
              return
            }
            create.mutate(name.trim(), {
              onSuccess: (skill) =>
                navigate(skillPaths.skill(workspace.slug, project.slug, skill.id)),
            })
          }}
        >
          <DialogHeader title={t('create.title')} />
          <DialogBody className="grid gap-4">
            <DialogDescription>{t('create.lead')}</DialogDescription>
            <FormField
              label={t('create.name')}
              help={t('create.nameHelp')}
              error={missing ? t('create.nameRequired') : undefined}
            >
              <Input
                autoFocus
                value={name}
                maxLength={120}
                placeholder={t('create.namePlaceholder')}
                onChange={(event) => {
                  setName(event.target.value)
                  setMissing(false)
                }}
              />
            </FormField>
            {create.error ? <FormAlert>{skillError(create.error)}</FormAlert> : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('actions.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={create.isPending}>
              {t('create.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Copies a skill's draft into another project: a new draft approved there, independent after. */
export function DuplicateDialog({
  skill,
  workspace,
  project,
  onClose,
}: {
  skill: Pick<SkillSummary, 'id' | 'name'>
  workspace: Workspace
  project: Project
  onClose: () => void
}) {
  const { t } = useTranslation('skills')
  const navigate = useNavigate()
  const toast = useToast()
  const skillError = useSkillError()
  const projects = useProjects(workspace.id)
  const targets = (projects.data ?? []).filter((item) => item.id !== project.id && canEditIn(item))
  const [target, setTarget] = useState('')
  const preview = useDuplicateSkill(skill.id)
  const copy = useDuplicateSkill(skill.id)
  const chosen = targets.find((item) => item.id === target)
  const change = preview.data?.move_change

  useEffect(() => {
    if (target) preview.mutate({ project_id: target, dry_run: true })
    // The preview follows the chosen project only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target])

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="w-130">
        <DialogHeader title={t('duplicate.title', { name: skill.name })} />
        <DialogBody className="grid gap-4">
          <DialogDescription>{t('duplicate.lead')}</DialogDescription>
          {targets.length === 0 && !projects.isPending ? (
            <p className="text-sm text-fg-muted">{t('duplicate.noTarget')}</p>
          ) : (
            <FormField label={t('duplicate.target')}>
              <Select value={target} onChange={(event) => setTarget(event.target.value)}>
                <option value="" disabled>
                  {t('duplicate.choose')}
                </option>
                {targets.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
          )}
          {target ? (
            <MoveAudience
              workspaceId={workspace.id}
              change={preview.isPending ? undefined : (change ?? null)}
              what={t('duplicate.what')}
              loading={preview.isPending}
              error={preview.error}
            />
          ) : null}
          {copy.error ? <FormAlert>{skillError(copy.error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('actions.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            disabled={!chosen || preview.isPending || !change}
            loading={copy.isPending}
            onClick={() =>
              copy.mutate(
                { project_id: target, confirm_widening: change?.widening ?? false },
                {
                  onSuccess: (result) => {
                    toast({ title: t('duplicate.done', { project: chosen!.name }) })
                    onClose()
                    if (result.skill) {
                      navigate(skillPaths.skill(workspace.slug, chosen!.slug, result.skill.id))
                    }
                  },
                },
              )
            }
          >
            {change?.widening ? t('duplicate.confirmWidening') : t('duplicate.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
