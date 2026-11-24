import { Plus, TriangleAlert } from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { pagePaths } from '@/features/pages/paths'
import { useMembers } from '@/features/people/api'
import { ToolPage } from '@/features/shell/ToolPage'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { SourcesFrame, gutter } from '@/features/sources/parts'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import type { Rule } from './api'
import { useCreateRule, useRule, useTimeZone, useUpdateRule } from './api'
import type { Draft, Problem } from './draft'
import {
  behaviourChanged,
  checkDraft,
  cleanConditions,
  draftOf,
  newDraft,
  problemOf,
  toCreate,
} from './draft'
import { FrequencyPreview } from './FrequencyPreview'
import { ActionEditor, ConditionsEditor, TriggerEditor } from './PartEditors'
import { ruleScopes } from './parts'
import { paths } from '@/lib/paths'
import { automationPaths } from './paths'
import type { Part, SentenceContext } from './sentence'
import { describeRule, modeOf, ruleName, usesConditions } from './sentence'
import { MatchPreview } from './MatchPreview'
import { TestPanel } from './TestPanel'
import './automations.css'
import { useSentenceContext } from './useSentence'

/** /w/:workspace/automations/new and /:ruleId/edit: a rule written as a sentence. */
export function RuleEditorPage() {
  const { t } = useTranslation('automations')
  const { ruleId } = useParams()
  const [params] = useSearchParams()
  const workspace = useCurrentWorkspace()
  const rule = useRule(ruleId)
  const projects = useProjects(workspace.id)
  // Started from a project's tab, the path names the project it came from.
  const startedIn = projects.data?.find((project) => project.id === params.get('project'))
  const current = ruleId ? t('editor.editTitle') : t('editor.newTitle')
  usePageTitle(
    ...(startedIn
      ? [
          { label: startedIn.name, href: paths.project(workspace.slug, startedIn.slug) },
          {
            label: t('title'),
            href: paths.projectTab(workspace.slug, startedIn.slug, 'automations'),
          },
          current,
        ]
      : [{ label: t('title'), href: automationPaths.home(workspace.slug) }, current]),
  )
  if ((ruleId && rule.isPending) || projects.isPending) return <EditorSkeleton />
  if (rule.isError) {
    if (isApiError(rule.error, 404)) return <NoAccess />
    return <LoadError error={rule.error} onRetry={rule.refetch} />
  }
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (rule.data && !rule.data.can_edit) return <NoAccess rule={rule.data} />
  const editing = rule.data
  if (editing?.action.type === 'database_action' && editing.action.operation === 'steps') {
    const project = projects.data.find((project) => project.id === editing.project_id)
    if (project) {
      const path = pagePaths.page(workspace.slug, project.slug, editing.action.database_id)
      return <Navigate replace to={`${path}?automations=panel&automationRule=${editing.id}`} />
    }
  }
  const scopes = ruleScopes(workspace, projects.data)
  if (!rule.data && scopes.length === 0) return <NoAccess />
  return (
    <Editor key={rule.data?.id ?? 'new'} workspace={workspace} rule={rule.data} scopes={scopes} />
  )
}

function EditorSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto grid w-full max-w-200 gap-4 px-5 pt-8 sm:px-10 sm:pt-12">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="h-8 w-1/3" />
      <Skeleton className="mt-6 h-24 w-full rounded-lg" />
      <Skeleton className="h-40 w-full rounded-lg" />
    </div>
  )
}

function NoAccess({ rule }: { rule?: Rule }) {
  const { t } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  return (
    <Page title={t('editor.noAccessTitle')}>
      <EmptyState
        title={t('editor.noAccessTitle')}
        description={
          rule
            ? rule.project_id
              ? t('editor.noAccessProject')
              : t('editor.noAccessWorkspace')
            : t('editor.noAccessCreate')
        }
        actions={
          <Button asChild variant="primary">
            <Link
              to={
                rule
                  ? automationPaths.rule(workspace.slug, rule.id)
                  : automationPaths.home(workspace.slug)
              }
            >
              {rule ? t('editor.viewRule') : t('detail.back')}
            </Link>
          </Button>
        }
      />
    </Page>
  )
}

function Editor({
  workspace,
  rule,
  scopes,
}: {
  workspace: Workspace
  rule: Rule | undefined
  scopes: (string | null)[]
}) {
  const { t } = useTranslation('automations')
  const navigate = useNavigate()
  const notify = useToast()
  const [params] = useSearchParams()
  const me = useMe().data
  const projects = useProjects(workspace.id).data ?? []
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data ?? []
  const timeZone = useTimeZone(workspace)
  const requested = params.get('project')
  const [draft, setDraft] = useState<Draft>(() =>
    rule
      ? draftOf(rule)
      : newDraft(
          requested && scopes.includes(requested)
            ? requested
            : scopes.includes(null)
              ? null
              : scopes[0]!,
        ),
  )
  const [serverProblem, setServerProblem] = useState<Problem | null>(null)
  const [showProblems, setShowProblems] = useState(false)
  const [open, setOpen] = useState<Part | null>(null)
  const frequencyId = useId()
  const ctx = useSentenceContext(workspace, [draft], { frequency: true })
  const create = useCreateRule(workspace.id)
  const update = useUpdateRule()

  const change = (next: Draft) => {
    setDraft(next)
    setServerProblem(null)
  }
  const local = checkDraft(draft)
  const problems = [...(showProblems ? local : []), ...(serverProblem ? [serverProblem] : [])]
  const problemFor = (part: Problem['part']) => problems.find((problem) => problem.part === part)
  const message = (problem: Problem) =>
    problem.key === 'server'
      ? (problem.detail ?? t('editor.problems.server'))
      : t(`editor.problems.${problem.key}` as 'editor.problems.server')

  const suggested = suggestedName(draft, t)
  const name = draft.name.trim() || suggested
  const changedBehaviour = rule ? behaviourChanged(draft, rule) : true
  const owner = rule?.owner_id
  const ownerName =
    owner === me?.user.id
      ? null
      : (members.find((member) => member.user_id === owner)?.name ?? null)

  const save = () => {
    setShowProblems(true)
    if (local.length) {
      setOpen(
        local[0]!.part === 'name' || local[0]!.part === 'general' ? null : (local[0]!.part as Part),
      )
      return
    }
    const onError = (error: unknown) => setServerProblem(problemOf(error))
    if (!rule) {
      create.mutate(toCreate(draft, name), {
        onSuccess: (created) => {
          notify({ title: t('editor.created', { name }) })
          void navigate(automationPaths.rule(workspace.slug, created.id))
        },
        onError,
      })
      return
    }
    update.mutate(
      {
        ruleId: rule.id,
        name,
        enabled: draft.enabled,
        ...(changedBehaviour
          ? {
              trigger: draft.trigger,
              conditions: cleanConditions(draft.conditions),
              action: draft.action,
            }
          : {}),
      },
      {
        onSuccess: () => {
          notify({ title: t('editor.saved', { name }) })
          void navigate(automationPaths.rule(workspace.slug, rule.id))
        },
        onError,
      },
    )
  }

  const pending = create.isPending || update.isPending
  // A new rule started from a project's tab goes back there when cancelled.
  const startedIn = rule ? undefined : projects.find((project) => project.id === requested)
  const back = rule
    ? automationPaths.rule(workspace.slug, rule.id)
    : startedIn
      ? paths.projectTab(workspace.slug, startedIn.slug, 'automations')
      : automationPaths.home(workspace.slug)
  const general = problemFor('general')
  const scopeLabel = (scope: string | null) =>
    scope === null
      ? t('scope.workspaceLong')
      : t('scope.projectNamed', {
          name: projects.find((project) => project.id === scope)?.name ?? '',
        })

  return (
    <ToolPage mode="scroll">
      <SourcesFrame
        title={rule ? ruleName(rule, t) : t('editor.newTitle')}
        lead={rule ? undefined : t('editor.lead')}
      >
        <TopBarSlot slot="actions">
          <Button asChild size="sm" variant="ghost">
            <Link to={back}>{t('editor.cancel')}</Link>
          </Button>
          <Button type="submit" form="rule-form" size="sm" variant="primary" loading={pending}>
            {rule ? t('editor.save') : t('editor.create')}
          </Button>
        </TopBarSlot>
        <form
          id="rule-form"
          className={cn(gutter, 'grid max-w-200 gap-8')}
          onSubmit={(event) => {
            event.preventDefault()
            save()
          }}
        >
          <div className="grid items-start gap-4 sm:grid-cols-[1fr_minmax(0,16rem)]">
            <FormField
              label={t('editor.name')}
              help={draft.name.trim() ? undefined : t('editor.nameHelp')}
            >
              <Input
                maxLength={120}
                placeholder={suggested}
                value={draft.name}
                onChange={(event) => change({ ...draft, name: event.target.value })}
              />
            </FormField>
            <FormField label={t('editor.scope')}>
              <Select
                value={draft.project_id ?? ''}
                disabled={Boolean(rule)}
                onChange={(event) => {
                  const project_id = event.target.value || null
                  change({
                    ...draft,
                    project_id,
                    conditions: project_id
                      ? { ...draft.conditions, project_ids: [] }
                      : draft.conditions,
                  })
                }}
              >
                {(rule ? [rule.project_id] : scopes).map((scope) => (
                  <option key={scope ?? 'workspace'} value={scope ?? ''}>
                    {scopeLabel(scope)}
                  </option>
                ))}
              </Select>
            </FormField>
          </div>

          <section aria-labelledby="rule-sentence" className="grid gap-3">
            <h2 id="rule-sentence" className="text-sm font-semibold">
              {t('editor.whatItDoes')}
            </h2>
            <div className="rounded-lg border border-border bg-surface px-5 py-5 sm:px-7 sm:py-6">
              <SentenceBuilder
                draft={draft}
                onChange={change}
                workspace={workspace}
                ctx={ctx}
                open={open}
                onOpenChange={setOpen}
                timeZone={timeZone}
                invalid={(part) => Boolean(problemFor(part))}
              />
              {(['trigger', 'conditions', 'action'] as const).map((part) => {
                const problem = problemFor(part)
                return problem ? (
                  <p
                    key={part}
                    role="alert"
                    className="mt-3 flex items-start gap-1.5 text-sm leading-snug text-danger-text"
                  >
                    <TriangleAlert aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
                    <span>
                      <span className="font-semibold">{t(`editor.parts.${part}`)}</span>
                      {' · '}
                      {message(problem)}
                    </span>
                  </p>
                ) : null
              })}
            </div>
            {usesConditions(draft) ? <MatchPreview workspace={workspace} draft={draft} /> : null}
            <p className="text-sm text-fg-muted">
              {!rule
                ? t('editor.owner.new')
                : !ownerName
                  ? t('editor.owner.you')
                  : changedBehaviour
                    ? t('editor.owner.takeOver', { name: ownerName })
                    : t('editor.owner.other', { name: ownerName })}
            </p>
          </section>

          <TestPanel
            workspace={workspace}
            draft={draft}
            rule={rule}
            onProblem={(problem) => {
              setServerProblem(problem)
              if (problem) setShowProblems(true)
            }}
          />

          {general ? <FormAlert>{message(general)}</FormAlert> : null}
          {create.isError && !serverProblem ? (
            <FormAlert>{errorMessage(create.error)}</FormAlert>
          ) : null}

          <div className="grid gap-3">
            <FrequencyPreview id={frequencyId} draft={draft} ctx={ctx} />
            <Switch
              aria-describedby={frequencyId}
              label={<span className="text-sm">{t('editor.enabled')}</span>}
              checked={draft.enabled}
              onCheckedChange={(enabled) => change({ ...draft, enabled })}
            />
          </div>
        </form>
      </SourcesFrame>
    </ToolPage>
  )
}

function suggestedName(draft: Draft, t: SentenceContext['t']): string {
  const action = draft.action
  if (action.type === 'living_block')
    return action.instruction.slice(0, 120) || t('names.living_block')
  return t(`names.${action.type}`)
}

/** The sentence with its trigger, conditions and action as buttons that open their editor. */
function SentenceBuilder({
  draft,
  onChange,
  workspace,
  ctx,
  open,
  onOpenChange,
  timeZone,
  invalid,
}: {
  draft: Draft
  onChange: (draft: Draft) => void
  workspace: Workspace
  ctx: SentenceContext
  open: Part | null
  onOpenChange: (part: Part | null) => void
  timeZone: string
  invalid: (part: Part) => boolean
}) {
  const { t } = useTranslation('automations')
  const segments = describeRule(draft, ctx)
  const conditionsShown = usesConditions(draft)
  const hasConditions = segments.some((segment) => segment.part === 'conditions')
  const editor = (part: Part): ReactNode => {
    const props = { draft, onChange, workspace }
    if (part === 'trigger') return <TriggerEditor {...props} timeZone={timeZone} />
    if (part === 'conditions') return <ConditionsEditor {...props} />
    return <ActionEditor {...props} />
  }
  const token = (part: Part, text: ReactNode, key: string | number, dashed = false) => (
    <Popover
      key={key}
      open={open === part}
      onOpenChange={(next) => onOpenChange(next ? part : null)}
    >
      <PopoverTrigger asChild>
        {dashed ? (
          <button
            type="button"
            aria-label={t('editor.narrow')}
            aria-invalid={invalid(part) || undefined}
            className={cn(
              'inline-flex cursor-pointer items-center gap-1 rounded-sm border border-dashed border-border-control px-2 py-0.5 text-sm font-medium text-fg-muted',
              'transition-colors duration-(--duration-fast) ease-out hover:bg-secondary-soft hover:text-fg data-[state=open]:bg-secondary-soft',
              'aria-invalid:border-danger aria-invalid:text-danger-text',
            )}
          >
            {text}
          </button>
        ) : (
          // A span, not a button: a button cannot wrap across lines inside the sentence.
          <span
            role="button"
            tabIndex={0}
            aria-label={t('editor.editPart', {
              part: t(`editor.parts.${part}`),
              text: typeof text === 'string' ? text : '',
            })}
            aria-invalid={invalid(part) || undefined}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                event.currentTarget.click()
              }
            }}
            className={cn(
              'syna-token cursor-pointer rounded-xs px-0.5 text-secondary-text [box-decoration-break:clone]',
              'underline decoration-secondary/40 decoration-dotted decoration-2 underline-offset-[0.3em]',
              'transition-[background-color,text-decoration-color] duration-(--duration-fast) ease-out',
              'hover:bg-secondary-soft hover:decoration-secondary data-[state=open]:bg-secondary-soft data-[state=open]:decoration-secondary',
              'aria-invalid:text-danger-text aria-invalid:decoration-danger',
            )}
          >
            {text}
          </span>
        )}
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className={cn(
          'max-h-[min(36rem,var(--radix-popover-content-available-height))] overflow-y-auto p-4',
          part === 'conditions' ? 'w-104' : 'w-96',
        )}
      >
        <p className="mb-3 text-xs font-semibold text-fg-subtle">{t(`editor.parts.${part}`)}</p>
        {editor(part)}
      </PopoverContent>
    </Popover>
  )
  return (
    <div className="grid gap-4">
      <p className="font-display text-xl leading-[1.9] font-medium tracking-heading text-fg sm:text-2xl sm:leading-[1.8]">
        {segments.map((segment, index) =>
          segment.part === 'text' ? (
            <span key={index}>{segment.text}</span>
          ) : (
            token(segment.part, segment.text, index)
          ),
        )}
      </p>
      {conditionsShown && !hasConditions ? (
        <div>
          {token(
            'conditions',
            <>
              <Plus aria-hidden className={iconSm} />
              {modeOf(draft) === 'batch' ? t('editor.addConditionBatch') : t('editor.addCondition')}
            </>,
            'add',
            true,
          )}
        </div>
      ) : null}
    </div>
  )
}
