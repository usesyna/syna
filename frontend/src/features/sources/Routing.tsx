import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
import {
  ArrowDown,
  ArrowUp,
  ExternalLink,
  Lightbulb,
  Pencil,
  Plus,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, projectQuery, useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Switch } from '@/components/ui/Checkbox'
import { iconSm } from '@/components/ui/icon'
import { Input, Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths, webHref } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  acceptRoutingRule,
  createRoutingRule,
  deleteRoutingRule,
  fileUnrouted,
  isRoutingQuery,
  reorderRoutingRules,
  sourceKeys,
  storeConnection,
  updateConnection,
  updateRoutingRule,
  useRoutedItems,
  useRoutingPreview,
  useRoutingRules,
  useRuleAudience,
  useRuleSuggestions,
} from './api'
import type {
  Connection,
  RouteConditions,
  RoutedItem,
  RoutingRule,
  RuleSuggestion,
  UnroutedItem,
} from './api'
import { When, useNow } from './parts'
import { RerouteNote } from './Reroute'
import {
  clausesOf,
  conditionsFrom,
  draftsOf,
  moved,
  placeOf,
  routeKey,
  routeOf,
  ruleLevel,
  ruleTargets,
  seedOfSuggestion,
  tally,
} from './ruleClauses'
import type { Clause, ClauseDraft, ClauseKind, Route, RuleSeed } from './ruleClauses'
import { AudiencePanel, assignableLevels } from './target'
import { ValuesInput } from './ValuesInput'

function Heading({ id, title, lead }: { id: string; title: ReactNode; lead?: ReactNode }) {
  return (
    <div className="mb-4">
      <h2 id={id} className="font-display text-lg font-semibold tracking-heading">
        {title}
      </h2>
      {lead ? <p className="mt-0.5 max-w-(--measure) text-sm text-fg-muted">{lead}</p> : null}
    </div>
  )
}

/** Refresh what a change of the rules or of what waits may have moved. */
function useRefresh() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ predicate: isRoutingQuery })
}

// --- The sentence of a rule ---------------------------------------------------

function useClauseText() {
  const { t } = useTranslation('sources')
  return (clause: Clause) => {
    const values = clause.values.join(t('routing.or'))
    return clause.kind === 'field'
      ? t('routing.when.field', { field: clause.field, values })
      : t(`routing.when.${clause.kind}`, { values })
  }
}

/** Where a rule files: "Acme / Syna", or a workspace the person is not in. */
export function Destination({
  workspaceId,
  projectId,
}: {
  workspaceId: string
  projectId: string | null
}) {
  const { t } = useTranslation('sources')
  const workspace = useWorkspaces().find((item) => item.id === workspaceId)
  const project = useProjects(workspace ? workspaceId : undefined).data?.find(
    (item) => item.id === projectId,
  )
  if (!workspace) return <b className="font-semibold">{t('routing.elsewhere')}</b>
  return (
    <b className="font-semibold">
      {workspace.name}
      {project ? ` / ${project.name}` : ''}
    </b>
  )
}

export function LevelOf({ workspaceId, rank }: { workspaceId: string; rank: number }) {
  const { t: tCommon } = useTranslation()
  const known = useWorkspaces().some((item) => item.id === workspaceId)
  const level = useLevels(known ? workspaceId : undefined).data?.find((item) => item.rank === rank)
  return <b className="font-semibold">{level ? levelName(level, tCommon) : rank}</b>
}

export function RuleSentence({
  rule,
}: {
  rule: Pick<RoutingRule, 'conditions' | 'workspace_id' | 'project_id' | 'level_rank' | 'private'>
}) {
  const { t } = useTranslation('sources')
  const clause = useClauseText()
  const clauses = clausesOf(rule.conditions)
  const where = <Destination workspaceId={rule.workspace_id} projectId={rule.project_id} />
  const level = <LevelOf workspaceId={rule.workspace_id} rank={rule.level_rank} />
  return (
    <p className="min-w-0 text-sm leading-relaxed">
      {clauses.length
        ? `${t('routing.if')} ${clauses.map(clause).join(t('routing.and'))}, `
        : `${t('routing.everything')} `}
      {t('routing.fileIn')} {where} {t('routing.at')} {level}
      {rule.private ? ` ${t('routing.privately')}` : ''}
    </p>
  )
}

const STATE_TONE = { active: 'success', pending: 'info', paused: 'warning' } as const

function RuleState({ rule }: { rule: RoutingRule }) {
  const { t } = useTranslation('sources')
  const reason = rule.state_message_code
    ? t(`routing.reasons.${rule.state_message_code.split('.').at(-1)}`, {
        defaultValue: rule.state_message ?? '',
      })
    : null
  return (
    <span className="grid justify-items-end gap-0.5 text-right">
      <Badge tone={STATE_TONE[rule.state]}>{t(`routing.state.${rule.state}`)}</Badge>
      {rule.state === 'paused' && reason ? (
        <span className="max-w-56 text-xs text-fg-subtle">{reason}</span>
      ) : null}
    </span>
  )
}

// --- The rules of a connection ----------------------------------------------------

export function RulesSection({
  connection,
  seed: asked,
  onSeedUsed,
}: {
  connection: Connection
  /** A new rule filled in beforehand, from an item that waits. */
  seed?: RuleSeed
  onSeedUsed?: () => void
}) {
  const { t } = useTranslation('sources')
  const notify = useToast()
  const refresh = useRefresh()
  const rules = useRoutingRules(connection.id)
  // A suggestion picked here, else the rule asked for by the address.
  const [picked, setPicked] = useState<RuleSeed>()
  const seed = picked ?? asked
  const failed = (error: Error) =>
    notify({ tone: 'error', title: t('routing.failed'), description: errorMessage(error) })
  const reorder = useMutation({
    mutationFn: (ids: string[]) => reorderRoutingRules(connection.id, ids),
    onSettled: refresh,
    onError: failed,
  })
  // Changed since it was listed (edited, accepted or refused by someone else): listed again
  // as it is now, for a new decision.
  const undecided = (error: Error) =>
    isApiError(error, 409) ? notify({ title: t('routing.changed') }) : failed(error)
  // Both decisions are about the rule as listed: its revision goes with them, and removing
  // one that waits is a refusal, which holds only while it still waits.
  const remove = useMutation({
    mutationFn: (rule: RoutingRule) =>
      deleteRoutingRule(connection.id, rule.id, {
        revision: rule.updated_at,
        refusing: rule.state === 'pending',
      }),
    onSuccess: (_, rule) =>
      notify({ title: rule.state === 'pending' ? t('routing.refused') : t('routing.removed') }),
    onSettled: refresh,
    onError: undecided,
  })
  const accept = useMutation({
    mutationFn: (rule: RoutingRule) => acceptRoutingRule(connection.id, rule.id, rule.updated_at),
    onSuccess: () => notify({ title: t('routing.accepted') }),
    onSettled: refresh,
    onError: undecided,
  })
  const busy = reorder.isPending || remove.isPending || accept.isPending
  const list = rules.data ?? []
  // The rule whose editor or audience is open.
  const [open, setOpen] = useState<string | null>(null)
  const toggle = (key: string) => setOpen((value) => (value === key ? null : key))
  return (
    <section aria-labelledby="routing-title" className="grid gap-8">
      <div>
        <Heading id="routing-title" title={t('routing.title')} lead={t('routing.lead')} />
        {rules.isPending ? (
          <ListLoading rows={2} />
        ) : rules.isError ? (
          <LoadError error={rules.error} onRetry={rules.refetch} />
        ) : (
          <ol className="border-t border-border">
            {list.map((rule, index) => (
              <li
                key={rule.id}
                className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-3"
              >
                <span className="flex items-center gap-0.5">
                  <IconButton
                    size="xs"
                    label={t('routing.up')}
                    icon={<ArrowUp aria-hidden className={iconSm} />}
                    disabled={busy || index === 0}
                    onClick={() => {
                      const next = moved(list, index, -1)
                      if (next) reorder.mutate(next.map((item) => item.id))
                    }}
                  />
                  <span className="w-5 text-center text-xs font-semibold text-fg-subtle tabular-nums">
                    {index + 1}
                  </span>
                  <IconButton
                    size="xs"
                    label={t('routing.down')}
                    icon={<ArrowDown aria-hidden className={iconSm} />}
                    disabled={busy || index === list.length - 1}
                    onClick={() => {
                      const next = moved(list, index, 1)
                      if (next) reorder.mutate(next.map((item) => item.id))
                    }}
                  />
                </span>
                <div className="min-w-0 flex-1 basis-60">
                  <RuleSentence rule={rule} />
                </div>
                <RuleState rule={rule} />
                <span className="flex gap-1">
                  {rule.state === 'pending' ? (
                    <Button size="sm" disabled={busy} onClick={() => accept.mutate(rule)}>
                      {t('routing.accept')}
                    </Button>
                  ) : null}
                  <IconButton
                    label={t('routing.audience')}
                    icon={<Users aria-hidden className={iconSm} />}
                    aria-pressed={open === `audience:${rule.id}`}
                    onClick={() => toggle(`audience:${rule.id}`)}
                  />
                  <IconButton
                    label={t('routing.edit')}
                    icon={<Pencil aria-hidden className={iconSm} />}
                    aria-pressed={open === `edit:${rule.id}`}
                    disabled={busy}
                    onClick={() => toggle(`edit:${rule.id}`)}
                  />
                  <IconButton
                    label={t('routing.remove')}
                    icon={<Trash2 aria-hidden className={iconSm} />}
                    disabled={busy}
                    onClick={() => remove.mutate(rule)}
                  />
                </span>
                {open === `audience:${rule.id}` ? (
                  <div className="basis-full">
                    <RuleAudience connection={connection} rule={rule} />
                  </div>
                ) : null}
                {open === `edit:${rule.id}` ? (
                  <div className="basis-full">
                    <RuleComposer
                      connection={connection}
                      rule={rule}
                      onDone={() => setOpen(null)}
                    />
                  </div>
                ) : null}
              </li>
            ))}
            <Fallback connection={connection} />
          </ol>
        )}
        {rules.isSuccess ? <RerouteNote connection={connection} /> : null}
      </div>
      <SuggestedRules connection={connection} onPick={setPicked} />
      <RuleComposer
        key={seed?.key ?? 'new'}
        connection={connection}
        seed={seed}
        onAdded={() => {
          setPicked(undefined)
          onSeedUsed?.()
        }}
      />
      <RoutedSection connection={connection} rules={list} />
    </section>
  )
}

// --- A new rule -------------------------------------------------------------------

const KINDS: ClauseKind[] = ['labels', 'field', 'item_types', 'authors', 'text']
const EMPTY_CLAUSE: ClauseDraft = { kind: 'labels', field: '', text: '' }

/** A new clause, of the first kind the others do not test yet. */
function nextClause(drafts: ClauseDraft[]): ClauseDraft {
  const kind = KINDS.find(
    (item) => item === 'field' || !drafts.some((draft) => draft.kind === item),
  )
  return { ...EMPTY_CLAUSE, kind: kind ?? 'field' }
}

/** The word that opens a line of the rule, in a column of its own so the lines align. */
function Lead({ htmlFor, children }: { htmlFor?: string; children: ReactNode }) {
  const Tag = htmlFor ? 'label' : 'span'
  return (
    <Tag
      htmlFor={htmlFor}
      className="flex h-(--control-md) w-14 shrink-0 items-center text-sm font-semibold"
    >
      {children}
    </Tag>
  )
}

/** Room for the lines under the first, past the column of the leading words. */
const PAST_LEAD = 'pl-[calc(3.5rem+0.75rem)]'

function ClauseRow({
  draft,
  first,
  taken,
  valuesHelp,
  onChange,
  onRemove,
}: {
  draft: ClauseDraft
  first: boolean
  /** The kinds other clauses test: each but a field is tested once. */
  taken: ClauseKind[]
  /** The note on typing values, said once under the clauses. */
  valuesHelp: string
  onChange: (draft: Partial<ClauseDraft>) => void
  onRemove: () => void
}) {
  const { t } = useTranslation('sources')
  const id = useId()
  const { kind } = draft
  return (
    <div className="flex items-start gap-x-3">
      <Lead htmlFor={`${id}-kind`}>{first ? t('routing.what') : t('routing.andWhat')}</Lead>
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
        <Select
          id={`${id}-kind`}
          className="min-w-0 flex-1 basis-40 sm:max-w-52"
          value={kind}
          onChange={(event) => onChange({ kind: event.target.value as ClauseKind })}
        >
          {KINDS.map((item) => (
            <option key={item} value={item} disabled={item !== 'field' && taken.includes(item)}>
              {t(`routing.kinds.${item}`)}
            </option>
          ))}
        </Select>
        {kind === 'field' ? (
          <>
            <Input
              aria-label={t('routing.field')}
              aria-describedby={`${id}-field-help`}
              placeholder={t('routing.fieldPlaceholder')}
              className="min-w-0 grow basis-36 sm:w-36 sm:grow-0"
              value={draft.field}
              maxLength={64}
              onChange={(event) => onChange({ field: event.target.value })}
            />
            <span id={`${id}-field-help`} className="sr-only">
              {t('routing.fieldHelp')}
            </span>
          </>
        ) : null}
        <span className="flex min-w-0 flex-[2] basis-56 items-center gap-2 sm:max-w-md">
          <label htmlFor={`${id}-values`} className="shrink-0 text-sm text-fg-muted">
            {t(kind === 'text' ? 'routing.contains' : 'routing.values')}
          </label>
          {kind === 'text' ? (
            <Input
              id={`${id}-values`}
              aria-describedby={`${id}-text-help`}
              placeholder={t('routing.textPlaceholder')}
              className="min-w-0 flex-1"
              value={draft.text}
              maxLength={500}
              onChange={(event) => onChange({ text: event.target.value })}
            />
          ) : (
            <ValuesInput
              id={`${id}-values`}
              aria-describedby={valuesHelp}
              placeholder={t('routing.valuesPlaceholder')}
              className="min-w-0 flex-1"
              value={draft.text}
              onChange={(text) => onChange({ text })}
            />
          )}
          {kind === 'text' ? (
            <span id={`${id}-text-help`} className="sr-only">
              {t('routing.textHelp')}
            </span>
          ) : null}
          <IconButton
            label={t('routing.removeClause')}
            icon={<X aria-hidden className={iconSm} />}
            onClick={onRemove}
          />
        </span>
      </div>
    </div>
  )
}

export function RuleComposer({
  connection,
  rule,
  seed,
  onDone,
  onAdded,
}: {
  connection: Connection
  /** The rule to change; a new rule without it. */
  rule?: RoutingRule
  /** What a new rule starts from. */
  seed?: RuleSeed
  onDone?: () => void
  onAdded?: () => void
}) {
  const { t } = useTranslation('sources')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const refresh = useRefresh()
  const current = useCurrentWorkspace()
  const companies = useWorkspaces().filter(
    (item) => item.kind === 'company' && item.role !== 'guest',
  )
  const projectLists = useQueries({ queries: companies.map((item) => projectQuery(item.id)) })
  // A rule files where its author administers the project; the workspace's admins accept it.
  const workspaces = ruleTargets(
    companies,
    (id) => projectLists[companies.findIndex((item) => item.id === id)]?.data,
  )
  // Every clause the rule tests, all of which must hold; none takes everything.
  const [drafts, setDrafts] = useState<ClauseDraft[]>(() =>
    rule ? draftsOf(rule.conditions) : seed ? draftsOf(seed.conditions) : [EMPTY_CLAUSE],
  )
  const form = useRef<HTMLFormElement>(null)
  const valuesHelp = useId()
  // A rule filled in beforehand is what the person came for: bring it into view.
  useEffect(() => {
    if (seed) form.current?.scrollIntoView({ block: 'center' })
  }, [seed])
  const change = (index: number, draft: Partial<ClauseDraft>) =>
    setDrafts((list) => list.map((item, at) => (at === index ? { ...item, ...draft } : item)))
  // What the rule files stays its owner's alone unless that is turned off here.
  const personal = connection.scope === 'personal'
  const [owned, setOwned] = useState(rule?.private ?? Boolean(connection.private))
  const [chosen, setWorkspaceId] = useState<string | null>(
    rule?.workspace_id ?? seed?.workspaceId ?? null,
  )
  const workspaceId =
    chosen ??
    (workspaces.some((item) => item.id === current.id) ? current.id : (workspaces[0]?.id ?? ''))
  const workspace = workspaces.find((item) => item.id === workspaceId)
  const projects = (useProjects(workspaceId || undefined).data ?? []).filter((item) =>
    isAdminRole(item.role),
  )
  const levels = assignableLevels(
    useLevels(workspaceId || undefined).data ?? [],
    workspace ?? current,
  )
  const [projectId, setProjectId] = useState(rule?.project_id ?? seed?.projectId ?? '')
  const project = projects.find((item) => item.id === projectId) ?? projects[0]
  const [levelRank, setLevelRank] = useState<number | null>(rule?.level_rank ?? null)
  // The lowest level a new rule starts from (the item it is made from, a suggestion): kept
  // apart from the level picked, so that it holds wherever the rule is then pointed.
  const minimum = rule ? null : (seed?.levelRank ?? null)
  // A level picked here, or the one a rule has, is sent as it is; otherwise it is a floor:
  // the project's level, or a higher one asked for, and the server keeps the project's
  // level should it have risen since.
  const [picked, setPicked] = useState(Boolean(rule))
  const level = ruleLevel(levels, project?.default_level_rank, picked ? levelRank : minimum, picked)
  const conditions = conditionsFrom(drafts)
  const preview = useRoutingPreview(connection.id, conditions ?? {}, conditions !== null, rule?.id)
  const save = useMutation({
    mutationFn: () => {
      const target = {
        project_id: project!.id,
        level_rank: level ?? null,
        at_least_project_level: !picked,
        ...(personal ? { private: owned } : {}),
      }
      if (rule) {
        return updateRoutingRule(connection.id, rule.id, {
          conditions: (conditions ?? {}) as RouteConditions,
          ...target,
        })
      }
      return createRoutingRule(connection.id, {
        conditions: (conditions ?? {}) as RouteConditions,
        ...target,
      })
    },
    onSuccess: (saved) => {
      notify({
        title: rule
          ? t('routing.saved')
          : saved.state === 'pending'
            ? t('routing.addedPending')
            : t('routing.added'),
      })
      if (!rule) {
        setDrafts([EMPTY_CLAUSE])
        onAdded?.()
      }
      onDone?.()
    },
    onSettled: refresh,
  })
  if (!workspaces.length) return null
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (project && conditions) save.mutate()
  }
  return (
    <form ref={form} onSubmit={submit} className="grid gap-4 rounded-md border border-border p-4">
      <h3 className="text-md font-semibold">
        {rule ? t('routing.edit') : seed ? t('routing.newFrom') : t('routing.new')}
      </h3>
      {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
      <div className="grid gap-2">
        {drafts.map((draft, index) => (
          <ClauseRow
            key={index}
            draft={draft}
            first={index === 0}
            taken={drafts.filter((_, at) => at !== index).map((item) => item.kind)}
            valuesHelp={valuesHelp}
            onChange={(next) => change(index, next)}
            onRemove={() => setDrafts((list) => list.filter((_, at) => at !== index))}
          />
        ))}
        {drafts.length ? null : <p className="text-sm text-fg-muted">{t('routing.catchAll')}</p>}
        <div
          className={cn('flex flex-wrap items-center gap-x-3 gap-y-1', drafts.length && PAST_LEAD)}
        >
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="-ml-2"
            onClick={() => setDrafts((list) => [...list, nextClause(list)])}
          >
            <Plus aria-hidden className={iconSm} />
            {t('routing.addClause')}
          </Button>
          <p
            id={valuesHelp}
            className={cn(
              'text-xs text-fg-subtle',
              !drafts.some((draft) => draft.kind !== 'text') && 'hidden',
            )}
          >
            {t('routing.valuesHelp')}
          </p>
        </div>
      </div>
      <div className="grid gap-2">
        <div className="flex items-start gap-x-3">
          <Lead>{t('routing.then')}</Lead>
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-sm text-fg-muted">
            <span>{t('routing.fileIn')}</span>
            <Select
              aria-label={t('routing.workspace')}
              className="min-w-0 flex-1 basis-36 sm:max-w-48"
              value={workspaceId}
              onChange={(event) => {
                setWorkspaceId(event.target.value)
                setProjectId('')
                setLevelRank(null)
                setPicked(false)
              }}
            >
              {workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </Select>
            <span className="flex min-w-0 flex-1 basis-44 items-center gap-2 sm:max-w-56">
              <span aria-hidden>/</span>
              <Select
                aria-label={t('routing.project')}
                className="min-w-0 flex-1"
                value={project?.id ?? ''}
                onChange={(event) => {
                  setProjectId(event.target.value)
                  setLevelRank(null)
                  setPicked(false)
                }}
              >
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </span>
            <span className="flex min-w-0 flex-1 basis-40 items-center gap-2 sm:max-w-48">
              <span>{t('routing.at')}</span>
              <Select
                aria-label={t('routing.level')}
                className="min-w-0 flex-1"
                value={level ?? ''}
                onChange={(event) => {
                  setLevelRank(Number(event.target.value))
                  setPicked(true)
                }}
              >
                {levels.map((item) => (
                  <option key={item.rank} value={item.rank}>
                    {levelName(item, tCommon)}
                  </option>
                ))}
              </Select>
            </span>
          </div>
        </div>
        {personal ? (
          <div className={cn('grid gap-1', PAST_LEAD)}>
            <Switch
              label={<span className="text-sm font-semibold">{t('routing.private')}</span>}
              checked={owned}
              onCheckedChange={setOwned}
              // A private source keeps what every rule files for its owner.
              disabled={Boolean(connection.private)}
            />
            <p className="pl-9.5 text-xs leading-snug text-fg-subtle">{t('routing.privateHelp')}</p>
          </div>
        ) : null}
        {workspaceId !== connection.workspace_id ? (
          <p className={cn('max-w-(--measure) text-xs text-fg-subtle', PAST_LEAD)}>
            {t('routing.otherWorkspace')}
          </p>
        ) : null}
      </div>
      <div className="grid gap-3 border-t border-border pt-3">
        <div className="flex flex-wrap items-center gap-3">
          <PreviewSummary active={conditions !== null} preview={preview} />
          <span className="ml-auto flex gap-2">
            {onDone ? (
              <Button type="button" size="sm" variant="ghost" onClick={onDone}>
                {t('routing.cancel')}
              </Button>
            ) : null}
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={!conditions || !project || save.isPending}
            >
              {rule ? t('routing.save') : t('routing.add')}
            </Button>
          </span>
        </div>
        {conditions ? <PreviewExamples preview={preview} /> : null}
      </div>
    </form>
  )
}

/** Rules worth adding, from what waits: each fills in the new rule, to check and add. */
function SuggestedRules({
  connection,
  onPick,
}: {
  connection: Connection
  onPick: (seed: RuleSeed) => void
}) {
  const { t } = useTranslation('sources')
  const found = useRuleSuggestions(connection.id).data ?? []
  if (!found.length) return null
  return (
    <section aria-labelledby="suggested-title" className="grid gap-2">
      <h3 id="suggested-title" className="flex items-center gap-2 text-md font-semibold">
        <Lightbulb aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        {t('suggested.title')}
      </h3>
      <ul className="border-t border-border">
        {found.map((item) => (
          <SuggestedRule key={suggestionKey(item)} found={item} onPick={onPick} />
        ))}
      </ul>
    </section>
  )
}

function suggestionKey(found: RuleSuggestion) {
  return `${found.suggestion.field}:${found.suggestion.value}`
}

function SuggestedRule({
  found,
  onPick,
}: {
  found: RuleSuggestion
  onPick: (seed: RuleSeed) => void
}) {
  const { t } = useTranslation('sources')
  const { suggestion } = found
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border py-3">
      <div className="grid min-w-0 flex-1 basis-60 gap-0.5">
        <RuleSentence
          rule={{
            conditions: found.conditions,
            workspace_id: suggestion.workspace_id,
            project_id: suggestion.project_id,
            level_rank: suggestion.level_rank,
            private: false,
          }}
        />
        <span className="text-xs text-fg-subtle">
          {t('suggested.why', { count: suggestion.count, waiting: found.waiting })}
        </span>
      </div>
      <Button size="sm" onClick={() => onPick(seedOfSuggestion(found))}>
        {t('suggested.use')}
      </Button>
    </li>
  )
}

type Preview = Pick<ReturnType<typeof useRoutingPreview>, 'data' | 'isPlaceholderData'>

/** How the conditions typed fare; while they are checked, the last answer is not theirs. */
export function PreviewSummary({ active, preview }: { active: boolean; preview: Preview }) {
  const { t } = useTranslation('sources')
  return (
    <p aria-live="polite" className="min-w-0 flex-1 basis-60 text-sm text-fg-muted">
      {!active
        ? t('routing.previewIdle')
        : preview.isPlaceholderData
          ? t('routing.previewPending')
          : preview.data
            ? [
                preview.data.checked && !preview.data.matched
                  ? t('routing.previewNone', { count: preview.data.checked })
                  : t('routing.preview', {
                      matched: preview.data.matched,
                      count: preview.data.checked,
                    }),
                preview.data.taken_first
                  ? t('routing.takenFirst', { count: preview.data.taken_first })
                  : null,
              ]
                .filter(Boolean)
                .join(' ')
            : null}
    </p>
  )
}

/**
 * What the conditions would take: what the last ones took stays, faded, until the current
 * ones are checked.
 */
export function PreviewExamples({ preview }: { preview: Preview }) {
  const { t } = useTranslation('sources')
  if (!preview.data?.examples.length) return null
  return (
    <div
      aria-busy={preview.isPlaceholderData}
      className={cn('grid gap-1', preview.isPlaceholderData && 'opacity-50')}
    >
      <p className="text-xs font-semibold text-fg-subtle">{t('routing.examples')}</p>
      <ul className="grid gap-0.5 text-sm">
        {preview.data.examples.map((title, index) => (
          <li key={index} className="truncate">
            {title}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Who reads what a rule files, for those who can open its project. */
function RuleAudience({ connection, rule }: { connection: Connection; rule: RoutingRule }) {
  const { t } = useTranslation('sources')
  const workspace = useWorkspaces().find((item) => item.id === rule.workspace_id)
  const levels = useLevels(workspace ? rule.workspace_id : undefined).data ?? []
  const audience = useRuleAudience(connection.id, rule.id, Boolean(workspace))
  if (!workspace || audience.isError) {
    return <p className="text-sm text-fg-muted">{t('routing.audienceHidden')}</p>
  }
  return <AudiencePanel audience={audience.data} levels={levels} workspace={workspace} />
}

/** For an instance source: where what no rule takes goes, and changing it. */
function Fallback({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const notify = useToast()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const workspaces = useWorkspaces().filter(
    (item) => item.kind === 'company' && isAdminRole(item.role),
  )
  const [workspaceId, setWorkspaceId] = useState(connection.workspace_id)
  const projects = (useProjects(open ? workspaceId : undefined).data ?? []).filter((item) =>
    ['owner', 'admin', 'editor'].includes(item.role),
  )
  const [projectId, setProjectId] = useState(connection.project_id ?? '')
  const save = useMutation({
    mutationFn: () =>
      updateConnection(connection.id, {
        ...(workspaceId !== connection.workspace_id ? { workspace_id: workspaceId } : {}),
        project_id: projectId || null,
      }),
    onSuccess: (saved) => {
      storeConnection(queryClient, saved)
      void queryClient.invalidateQueries({ queryKey: ['connections'] })
      notify({ title: t('routing.fallbackSaved') })
      setOpen(false)
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('routing.failed'), description: errorMessage(error) }),
  })
  const sentence = connection.project_id ? (
    <>
      {t('routing.restTo')}{' '}
      <Destination workspaceId={connection.workspace_id} projectId={connection.project_id} />
      {connection.level_rank !== null ? (
        <>
          {' '}
          {t('routing.at')}{' '}
          <LevelOf workspaceId={connection.workspace_id} rank={connection.level_rank} />
        </>
      ) : null}
      {/* Who reads it, said either way. */}
      {connection.private
        ? ` ${t('routing.privately')}`
        : connection.level_rank !== null
          ? t('routing.projectReaders')
          : ''}
    </>
  ) : (
    <>
      {t('routing.restWaits')}{' '}
      <Destination workspaceId={connection.workspace_id} projectId={null} />
    </>
  )
  return (
    <li className="grid gap-3 border-b border-border py-3 text-sm">
      <div className="flex flex-wrap items-center gap-x-4">
        <span className="w-[4.75rem] shrink-0" aria-hidden />
        <p className="min-w-0 flex-1 basis-60 text-fg-muted">{sentence}</p>
        {connection.scope === 'instance' && !open ? (
          <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
            {t('routing.changeFallback')}
          </Button>
        ) : null}
      </div>
      {open ? (
        <form
          className="grid gap-3 rounded-md border border-border p-4"
          onSubmit={(event) => {
            event.preventDefault()
            save.mutate()
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label={t('routing.workspace')}>
              <Select
                value={workspaceId}
                onChange={(event) => {
                  setWorkspaceId(event.target.value)
                  setProjectId('')
                }}
              >
                {workspaces.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('routing.project')}>
              <Select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
                <option value="">{t('routing.toSort')}</option>
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 basis-60 text-xs text-fg-subtle">
              {t('routing.fallbackNote')}
            </p>
            <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
              {t('routing.cancel')}
            </Button>
            <Button type="submit" size="sm" variant="primary" disabled={save.isPending}>
              {t('routing.save')}
            </Button>
          </div>
        </form>
      ) : null}
    </li>
  )
}

// --- Where items went --------------------------------------------------------------

// One hue per rule, in their order; what no rule sent stays neutral.
const RULE_TONES = [
  'bg-identity-1',
  'bg-identity-2',
  'bg-identity-3',
  'bg-identity-4',
  'bg-identity-5',
  'bg-identity-6',
]

function toneOf(route: Route): string {
  return route.kind === 'rule'
    ? RULE_TONES[route.position % RULE_TONES.length]!
    : route.kind === 'removed' || route.kind === 'anyRule'
      ? 'bg-fg-subtle'
      : 'bg-border-control'
}

function useRouteName() {
  const { t } = useTranslation('sources')
  return (route: Route) =>
    route.kind === 'rule'
      ? t('routed.rule', { position: route.position + 1 })
      : t(`routed.via.${route.kind}`)
}

/** The routing log: where the latest items the person reads went, and what sent them. */
function RoutedSection({ connection, rules }: { connection: Connection; rules: RoutingRule[] }) {
  const { t } = useTranslation('sources')
  const log = useRoutedItems(connection.id)
  const name = useRouteName()
  const now = useNow()
  const ids = rules.map((rule) => rule.id)
  const items = log.data ?? []
  const counts = tally(items.map((item) => routeOf(item, ids)))
  return (
    <section aria-labelledby="routed-title">
      <Heading id="routed-title" title={t('routed.title')} lead={t('routed.lead')} />
      {log.isPending ? (
        <ListLoading rows={3} />
      ) : log.isError ? (
        <LoadError error={log.error} onRetry={log.refetch} />
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('routed.empty')}</p>
      ) : (
        <>
          <div aria-hidden className="flex h-2.5 gap-0.5 overflow-hidden rounded-full">
            {counts.map(({ route, count }) => (
              <i
                key={routeKey(route)}
                className={cn('block h-full', toneOf(route))}
                style={{ flexGrow: count }}
              />
            ))}
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-fg-muted">
            {counts.map(({ route, count }) => (
              <li key={routeKey(route)} className="inline-flex items-center gap-1.5">
                <i aria-hidden className={cn('size-2 rounded-xs', toneOf(route))} />
                {name(route)} · <span className="tabular-nums">{count}</span>
              </li>
            ))}
          </ul>
          <ul className="mt-4 border-t border-border">
            {items.map((item) => (
              <RoutedRow key={item.item_id} item={item} route={routeOf(item, ids)} now={now} />
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

function RoutedRow({ item, route, now }: { item: RoutedItem; route: Route; now: number }) {
  const { t } = useTranslation('sources')
  const name = useRouteName()
  const workspace = useWorkspaces().find((entry) => entry.id === item.workspace_id)
  const title = item.title ?? t('restricted.untitled')
  const place = placeOf(item)
  return (
    <li className="grid gap-x-4 gap-y-0.5 border-b border-border py-2.5 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,18rem)_auto] sm:items-center">
      <span className="min-w-0 truncate">
        {workspace ? (
          <Link to={paths.memory(workspace.slug, item.item_id)} className="hover:underline">
            {title}
          </Link>
        ) : (
          title
        )}
        <small className="ml-1.5 text-xs text-fg-subtle">{item.type}</small>
      </span>
      <span className="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
        <i aria-hidden className={cn('size-2 shrink-0 rounded-xs', toneOf(route))} />
        <span className="min-w-0">
          <span className="block truncate">
            {name(route)}
            {place.filed ? (
              <>
                , <Destination {...place.filed} />
              </>
            ) : null}
          </span>
          {place.now ? (
            <span className="block truncate text-fg-subtle">
              {t('routed.now')}{' '}
              <Destination workspaceId={item.workspace_id} projectId={item.project_id} />
            </span>
          ) : null}
        </span>
      </span>
      <span className="text-xs text-fg-subtle tabular-nums sm:text-right">
        <When value={item.created_at} now={now} />
      </span>
    </li>
  )
}

// --- What waits for a destination -------------------------------------------------

export function UnroutedSection({
  items,
  isPending,
  error,
  onRetry,
  lead,
  ruleHref,
}: {
  items: UnroutedItem[]
  isPending?: boolean
  error?: Error | null
  onRetry?: () => void
  lead: ReactNode
  /** Where a rule is made from an item, for those who manage its source. */
  ruleHref?: (item: UnroutedItem) => string | undefined
}) {
  const { t } = useTranslation('sources')
  // Why there is no suggestion is said once for each kind of item, not on every row.
  const explained = new Set<string>()
  const said = new Set<string>()
  for (const item of items) {
    // Rows that show no note (restricted, waiting for their parent) leave it to the next one.
    if (item.suggestion || item.awaiting_parent || item.restricted) continue
    const field = Object.keys(item.fields)[0] ?? ''
    if (!said.has(field)) explained.add(item.id)
    said.add(field)
  }
  return (
    <section aria-labelledby="unrouted-title">
      <Heading id="unrouted-title" title={t('unrouted.title')} lead={lead} />
      {isPending ? (
        <ListLoading rows={2} />
      ) : error ? (
        <LoadError error={error} onRetry={onRetry} />
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('unrouted.empty')}</p>
      ) : (
        <ul className="border-t border-border">
          {items.map((item) => (
            <UnroutedRow
              key={item.id}
              item={item}
              ruleHref={ruleHref?.(item)}
              explained={explained.has(item.id)}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

export function reasonOf(item: UnroutedItem): 'parent' | 'restricted' | 'rule' | 'none' {
  if (item.awaiting_parent) return 'parent'
  if (item.restricted) return 'restricted'
  return item.rule_id ? 'rule' : 'none'
}

/** The item, its source and why it waits, with a link to it in the source. */
export function UnroutedTitle({ item }: { item: UnroutedItem }) {
  const { t } = useTranslation('sources')
  const title = item.title ?? t('restricted.untitled')
  // The source gives the address: only a web one is opened.
  const href = webHref(item.url)
  return (
    <div className="grid min-w-0 gap-0.5">
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-w-0 items-center gap-1.5 font-medium hover:underline"
        >
          <span className="truncate">{title}</span>
          <ExternalLink aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
        </a>
      ) : (
        <span className="truncate font-medium">{title}</span>
      )}
      <span className="text-xs text-fg-subtle">
        {[
          item.connection_name ?? t('unrouted.personalSource'),
          ...Object.values(item.fields).slice(0, 1),
          t(`unrouted.reason.${reasonOf(item)}`),
        ].join(' · ')}
      </span>
    </div>
  )
}

/** The fields of a source that group its items, as the server tries them. */
const FIELD_NAMES = [
  'repository',
  'project',
  'channel',
  'space',
  'team',
  'mailbox',
  'folder',
  'sender',
  'from',
] as const
type FieldName = (typeof FIELD_NAMES)[number]

function isFieldName(key: string | undefined): key is FieldName {
  return FIELD_NAMES.some((name) => name === key)
}

/** The level an item is suggested at: never below its project's level as it is now. */
function useSuggestedLevel(item: UnroutedItem): number | undefined {
  const { suggestion } = item
  const project = useProjects(suggestion?.workspace_id).data?.find(
    (entry) => entry.id === suggestion?.project_id,
  )
  if (!suggestion) return undefined
  return Math.max(suggestion.level_rank, project?.default_level_rank ?? 0)
}

/**
 * Where the item might go and why: a project where the items sharing its repository (or
 * channel...) already are. It only proposes; without a pattern it says so.
 */
export function SuggestionNote({
  item,
  explained = true,
}: {
  item: UnroutedItem
  /** False when a row above already said why items like it have no suggestion. */
  explained?: boolean
}) {
  const { t } = useTranslation('sources')
  const { suggestion } = item
  const level = useSuggestedLevel(item)
  if (item.awaiting_parent || item.restricted) return null
  if (!suggestion) {
    if (!explained) return null
    // The field in the words of the interface, as the source names it only in English.
    const key = Object.keys(item.fields)[0]
    const field = isFieldName(key) ? t(`suggestion.fields.${key}`) : null
    return (
      <p className="text-xs text-fg-subtle">
        {field ? t('suggestion.noneField', { field }) : t('suggestion.none')}
      </p>
    )
  }
  return (
    <p className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 text-sm">
      <span className="text-fg-muted">{t('suggestion.label')}</span>
      <Destination workspaceId={suggestion.workspace_id} projectId={suggestion.project_id} />
      <span className="text-fg-muted">{t('routing.at')}</span>
      <LevelOf workspaceId={suggestion.workspace_id} rank={level ?? suggestion.level_rank} />
      <span className="text-xs text-fg-subtle">
        {t('suggestion.why', {
          count: suggestion.count,
          field: suggestion.field,
          value: suggestion.value,
        })}
      </span>
    </p>
  )
}

/** Put it where it is suggested, put it in a project of choice, or make a rule from it. */
export function WaitingActions({
  item,
  ruleHref,
  onFiled,
}: {
  item: UnroutedItem
  ruleHref?: string
  onFiled?: () => void
}) {
  const { t } = useTranslation('sources')
  const notify = useToast()
  const refresh = useRefresh()
  const queryClient = useQueryClient()
  const projects = (useProjects(item.workspace_id).data ?? []).filter((entry) =>
    isAdminRole(entry.role),
  )
  const { suggestion } = item
  // The menu starts on the suggested project, when the person can file there.
  const [projectId, setProjectId] = useState('')
  const project =
    projects.find((entry) => entry.id === (projectId || suggestion?.project_id)) ?? projects[0]
  const suggestedLevel = useSuggestedLevel(item)
  const file = useMutation({
    mutationFn: (to: { projectId: string; levelRank?: number }) =>
      // The suggested level is a floor: a project level raised since is kept.
      fileUnrouted(item.id, to.projectId, to.levelRank, to.levelRank !== undefined),
    onSuccess: (_, to) => {
      const name = projects.find((entry) => entry.id === to.projectId)?.name ?? ''
      notify({ title: t('unrouted.filed', { project: name }) })
      void queryClient.invalidateQueries({ queryKey: sourceKeys.one(item.connection_id) })
      onFiled?.()
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('unrouted.failed'), description: errorMessage(error) }),
    onSettled: refresh,
  })
  // The menu starts on the suggested project when it lists it: its button sorts the item there,
  // at the suggested level, and a second button for the same would only repeat it.
  const offered = projects.some((entry) => entry.id === suggestion?.project_id)
  return (
    <div className="flex flex-wrap items-center gap-2">
      {suggestion && !offered ? (
        <Button
          size="sm"
          variant="primary"
          disabled={file.isPending}
          onClick={() =>
            file.mutate({
              projectId: suggestion.project_id,
              levelRank: suggestedLevel,
            })
          }
        >
          {t('suggestion.put')}
        </Button>
      ) : null}
      {projects.length ? (
        <span className="flex items-center gap-1">
          <Select
            aria-label={t('unrouted.project')}
            className="w-44"
            value={project?.id ?? ''}
            onChange={(event) => setProjectId(event.target.value)}
          >
            {projects.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
              </option>
            ))}
          </Select>
          <Button
            size="sm"
            variant={offered ? 'primary' : undefined}
            disabled={!project || file.isPending}
            onClick={() =>
              project &&
              file.mutate({
                projectId: project.id,
                // Filed where it is suggested: at the suggested level, as "Put it there" does.
                levelRank: project.id === suggestion?.project_id ? suggestedLevel : undefined,
              })
            }
          >
            {t('unrouted.file')}
          </Button>
        </span>
      ) : null}
      {ruleHref ? (
        <Button asChild size="sm" variant="ghost">
          <Link to={ruleHref}>{t('unrouted.makeRule')}</Link>
        </Button>
      ) : null}
    </div>
  )
}

function UnroutedRow({
  item,
  ruleHref,
  explained,
}: {
  item: UnroutedItem
  ruleHref?: string
  explained: boolean
}) {
  return (
    <li className="grid gap-2 border-b border-border py-3">
      <UnroutedTitle item={item} />
      <SuggestionNote item={item} explained={explained} />
      <WaitingActions item={item} ruleHref={ruleHref} />
    </li>
  )
}

// --- Rules into a workspace -------------------------------------------------------

/** For owners and admins: the rules of any source that file into this workspace. */
export function WorkspaceRulesSection({ rules }: { rules: RoutingRule[] }) {
  const { t } = useTranslation('sources')
  const notify = useToast()
  const refresh = useRefresh()
  const failed = (error: Error) => {
    // Changed since it was listed (edited, accepted or refused by someone else): listed
    // again as it is now, for a new decision.
    if (isApiError(error, 409)) notify({ title: t('routing.changed') })
    else notify({ tone: 'error', title: t('routing.failed'), description: errorMessage(error) })
  }
  // Both decisions are about the rule as listed: its revision goes with them, and removing
  // one that waits is a refusal, which holds only while it still waits.
  const accept = useMutation({
    mutationFn: (rule: RoutingRule) =>
      acceptRoutingRule(rule.connection_id, rule.id, rule.updated_at),
    onSuccess: () => notify({ title: t('routing.accepted') }),
    onSettled: refresh,
    onError: failed,
  })
  const remove = useMutation({
    mutationFn: (rule: RoutingRule) =>
      deleteRoutingRule(rule.connection_id, rule.id, {
        revision: rule.updated_at,
        refusing: rule.state === 'pending',
      }),
    onSuccess: (_, rule) =>
      notify({ title: rule.state === 'pending' ? t('routing.refused') : t('routing.removed') }),
    onSettled: refresh,
    onError: failed,
  })
  const busy = accept.isPending || remove.isPending
  const ordered = [...rules].sort(
    (a, b) => Number(b.state === 'pending') - Number(a.state === 'pending'),
  )
  return (
    <section aria-labelledby="incoming-title">
      <Heading id="incoming-title" title={t('routing.incoming')} lead={t('routing.incomingLead')} />
      <ul className="border-t border-border">
        {ordered.map((rule) => (
          <li
            key={rule.id}
            className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-3"
          >
            <div className="min-w-0 flex-1 basis-60">
              {/* Beyond the reader's access: removed unread, accepted by someone cleared. */}
              {rule.hidden ? (
                <p className="text-sm text-fg-muted">{t('routing.hidden')}</p>
              ) : (
                <RuleSentence rule={rule} />
              )}
            </div>
            <RuleState rule={rule} />
            <span className="flex gap-1">
              {rule.state === 'pending' && !rule.hidden ? (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  onClick={() => accept.mutate(rule)}
                >
                  {t('routing.accept')}
                </Button>
              ) : null}
              {rule.state === 'pending' ? (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => remove.mutate(rule)}
                >
                  {t('routing.refuse')}
                </Button>
              ) : (
                <IconButton
                  label={t('routing.remove')}
                  icon={<Trash2 aria-hidden className={iconSm} />}
                  disabled={busy}
                  onClick={() => remove.mutate(rule)}
                />
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}
