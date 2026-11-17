import { useMutation, useQuery } from '@tanstack/react-query'
import { CircleSlash, FlaskConical, Lightbulb, Quote, Tag } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, ApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { AutoExtractedBadge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useMemoryItem } from '@/features/memories/api'
import type { MemoryItem } from '@/features/memories/api'
import { ItemIcon } from '@/features/memories/marks'
import { useMembers } from '@/features/people/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import type { Conditions, DryRun, Rule } from './api'
import { createRule, dryRun, isItemAction } from './api'
import type { Draft, Problem } from './draft'
import { behaviourChanged, cleanConditions, problemOf, toCreate } from './draft'
import { ItemPicker } from './pickers'
import type { PickedItem } from './pickers'

/** The cheap conditions, checked here to offer the most recent item the rule would act on. */
export function matchesLocally(item: MemoryItem, conditions: Conditions, projectId: string | null) {
  if (projectId && item.project_id !== projectId) return false
  if (conditions.project_ids.length && !conditions.project_ids.includes(item.project_id))
    return false
  if (conditions.kinds.length && !conditions.kinds.includes(item.kind)) return false
  if (conditions.source_types.length && !conditions.source_types.includes(item.source_type)) {
    return false
  }
  if (conditions.exclude_source_types.includes(item.source_type)) return false
  if (
    conditions.connection_ids.length &&
    (!item.connection_id || !conditions.connection_ids.includes(item.connection_id))
  ) {
    return false
  }
  if (conditions.min_level_rank != null && item.level_rank < conditions.min_level_rank) return false
  if (conditions.max_level_rank != null && item.level_rank > conditions.max_level_rank) return false
  if (conditions.labels.length && !conditions.labels.some((label) => item.labels.includes(label))) {
    return false
  }
  const text = conditions.text_contains?.trim().toLocaleLowerCase()
  if (text && !`${item.title ?? ''} ${item.excerpt}`.toLocaleLowerCase().includes(text))
    return false
  return true
}

function useRecentMatch(workspace: Workspace, draft: Draft, enabled: boolean) {
  const conditions = cleanConditions(draft.conditions)
  const projectId =
    draft.project_id ??
    (conditions.project_ids.length === 1 ? conditions.project_ids[0] : undefined)
  return useQuery({
    queryKey: ['automations', 'sample', workspace.id, projectId ?? null, conditions],
    queryFn: async () => {
      const page = await unwrap(
        api.GET('/api/v1/memory/items', {
          params: {
            query: {
              workspace_id: workspace.id,
              project_id: projectId,
              kind: conditions.kinds.length === 1 ? conditions.kinds[0] : undefined,
              source_type:
                conditions.source_types.length === 1 ? conditions.source_types[0] : undefined,
              limit: 100,
            },
          },
        }),
      )
      return page.items.find((item) => matchesLocally(item, conditions, draft.project_id)) ?? null
    },
    enabled,
    staleTime: 30_000,
  })
}

/**
 * "Test this rule": what it would write on one item (or on its page), without
 * saving anything. A rule not saved yet, or with unsaved changes, is tried as a
 * disabled copy that is removed right after.
 */
export function TestPanel({
  workspace,
  draft,
  rule,
  name,
  onProblem,
}: {
  workspace: Workspace
  draft: Draft
  rule: Rule | undefined
  name: string
  onProblem: (problem: Problem | null) => void
}) {
  const { t } = useTranslation('automations')
  const itemRule = isItemAction(draft.action.type)
  const [picked, setPicked] = useState<PickedItem | null>(null)
  const recent = useRecentMatch(workspace, draft, itemRule && !picked)
  const item: PickedItem | null =
    picked ??
    (recent.data
      ? {
          id: recent.data.id,
          title: recent.data.title || recent.data.excerpt.slice(0, 80),
          kind: recent.data.kind,
          source_type: recent.data.source_type,
        }
      : null)

  const test = useMutation({
    mutationFn: async (): Promise<DryRun> => {
      const itemId = itemRule ? (item?.id ?? null) : null
      if (rule && !behaviourChanged(draft, rule)) return dryRun(rule.id, itemId)
      const copy = await createRule(workspace.id, {
        ...toCreate(draft, t('test.copyName', { name })),
        enabled: false,
      })
      try {
        return await dryRun(copy.id, itemId)
      } finally {
        await api.DELETE('/api/v1/automation-rules/{rule_id}', {
          params: { path: { rule_id: copy.id } },
        })
      }
    },
    onMutate: () => onProblem(null),
    onError: (error) => {
      const problem = problemOf(error)
      if (problem.part !== 'general') onProblem(problem)
    },
  })

  const waiting =
    test.error instanceof ApiError && test.error.code === 'automation_rule.waiting_for_model'
  return (
    <section
      aria-labelledby="rule-test"
      className="grid gap-4 rounded-lg border border-border bg-surface p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-start gap-3">
        <FlaskConical aria-hidden className="mt-1 text-fg-subtle" />
        <div className="min-w-0 flex-1 basis-60">
          <h2 id="rule-test" className="font-display text-lg font-semibold tracking-heading">
            {t('test.title')}
          </h2>
          <p className="text-sm text-fg-muted">
            {itemRule ? t('test.leadItem') : t('test.leadPage')}
          </p>
        </div>
      </div>

      {itemRule ? (
        <div className="grid gap-1.5">
          <p className="text-xs font-semibold text-fg-subtle">
            {picked ? t('test.chosen') : t('test.mostRecent')}
          </p>
          {picked ? (
            <ItemPicker
              workspace={workspace}
              projectId={draft.project_id}
              value={picked}
              onChange={setPicked}
            />
          ) : recent.isPending ? (
            <Skeleton className="h-8 w-full rounded-sm" />
          ) : (
            <>
              {item ? (
                <p className="flex min-h-(--control-md) items-center gap-2 rounded-sm border border-border bg-subtle px-2.5 text-sm">
                  <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
                  <span className="truncate">{item.title}</span>
                </p>
              ) : (
                <p className="text-sm text-fg-subtle">{t('test.noMatch')}</p>
              )}
              <details className="group">
                <summary className="cursor-pointer text-xs font-semibold text-secondary-text hover:underline">
                  {t('test.pickAnother')}
                </summary>
                <div className="mt-2">
                  <ItemPicker
                    workspace={workspace}
                    projectId={draft.project_id}
                    value={null}
                    onChange={setPicked}
                  />
                </div>
              </details>
            </>
          )}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="secondary"
          loading={test.isPending}
          disabled={itemRule && !item}
          onClick={() => test.mutate()}
        >
          {test.isPending ? t('test.running') : t('test.run')}
        </Button>
        <p className="text-xs text-fg-subtle">{t('test.nothingSaved')}</p>
      </div>

      <div aria-live="polite" className="grid gap-3">
        {test.isPending ? (
          <div aria-busy className="grid gap-2.5 rounded-md bg-subtle p-4">
            <Skeleton className="w-3/4" />
            <Skeleton className="w-1/2" />
            <Skeleton className="w-2/3" />
          </div>
        ) : test.isError ? (
          waiting ? (
            <p className="rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text">
              {t('test.waiting')}{' '}
              {isAdminRole(workspace.role) ? (
                <Link
                  to={paths.settings(workspace.slug, 'models')}
                  className="font-semibold underline"
                >
                  {t('fix.setUpModel')}
                </Link>
              ) : null}
            </p>
          ) : (
            <p
              role="alert"
              className="rounded-md bg-danger-soft px-3 py-2.5 text-sm text-danger-text"
            >
              {problemOf(test.error).detail ?? errorMessage(test.error)}
            </p>
          )
        ) : test.data ? (
          <DryRunResult result={test.data} workspace={workspace} />
        ) : null}
      </div>
    </section>
  )
}

function DryRunResult({ result, workspace }: { result: DryRun; workspace: Workspace }) {
  const { t } = useTranslation('automations')
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data ?? []
  const reasons = Object.entries(result.skipped).filter(([, count]) => count > 0)
  return (
    <div className="grid gap-3 rounded-md border border-border bg-subtle p-4 syna-appear">
      <p className="flex items-center gap-2 text-sm font-semibold">
        {result.status === 'would_write' ? (
          <span>
            {t(`test.would.${result.action}` as 'test.would.summarise', {
              defaultValue: t('test.wouldWrite'),
            })}
          </span>
        ) : (
          <>
            <CircleSlash aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
            <span>{result.status === 'skipped' ? t('test.skipped') : t('test.nothing')}</span>
          </>
        )}
        {result.status === 'would_write' &&
        ['summarise', 'extract_facts', 'classify', 'living_block'].includes(result.action) ? (
          <AutoExtractedBadge />
        ) : null}
      </p>

      {result.summary ? (
        <blockquote className="border-l-2 border-border-strong pl-3 text-md leading-relaxed">
          {result.summary}
        </blockquote>
      ) : null}

      {result.facts.length ? (
        <ul className="grid gap-2">
          {result.facts.map((fact, index) => (
            <li key={index} className="flex items-start gap-2 text-md">
              <Lightbulb aria-hidden className={cn(iconSm, 'mt-1 shrink-0 text-fg-subtle')} />
              <span>
                {fact.statement}{' '}
                {fact.evidence_ids.map((id) => (
                  <SourceChip key={id} itemId={id} workspace={workspace} />
                ))}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {result.action === 'classify' && result.status !== 'skipped' ? (
        result.labels.length ? (
          <ul aria-label={t('test.labels')} className="flex flex-wrap gap-1.5">
            {result.labels.map((label) => (
              <li
                key={label}
                className="inline-flex h-6 items-center gap-1 rounded-xs border border-dashed border-border-control px-2 text-xs font-medium"
              >
                <Tag aria-hidden className="size-3 text-fg-subtle" />
                {label}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-fg-muted">{t('test.noLabel')}</p>
        )
      ) : null}

      {result.action === 'notify' && result.status === 'would_write' ? (
        <p className="text-sm">
          {t('test.recipients', {
            names: new Intl.ListFormat(undefined, { type: 'conjunction' }).format(
              result.recipient_ids.map(
                (id) =>
                  members.find((member) => member.user_id === id)?.name ?? t('unknown.person'),
              ),
            ),
          })}
        </p>
      ) : null}

      {result.connection_inputs ? (
        <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
          {Object.entries(result.connection_inputs).map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="font-semibold text-fg-subtle">{key}</dt>
              <dd className="break-words whitespace-pre-wrap">{String(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      {result.statements.length ? (
        <ul className="grid list-disc gap-1.5 pl-5 text-md">
          {result.statements.map((statement, index) => (
            <li key={index}>
              {statement.text}{' '}
              {statement.source_ids.map((id) => (
                <SourceChip key={id} itemId={id} workspace={workspace} />
              ))}
            </li>
          ))}
        </ul>
      ) : (result.action === 'digest' || result.action === 'living_block') &&
        result.status !== 'skipped' ? (
        <p className="text-sm text-fg-muted">{t('test.noStatements')}</p>
      ) : null}

      {reasons.length ? (
        <ul className="grid gap-0.5 text-sm text-fg-muted">
          {reasons.map(([reason, count]) => (
            <li key={reason}>
              {t(`skipped.${reason}` as 'skipped.other', {
                count,
                defaultValue: t('skipped.other', { count, reason }),
              })}
            </li>
          ))}
        </ul>
      ) : null}

      {result.model_calls > 0 ? (
        <p className="text-xs text-fg-subtle">
          {t('test.modelCalls', { count: result.model_calls })}
        </p>
      ) : null}
    </div>
  )
}

/** A cited item: its title when the reader can open it. */
function SourceChip({ itemId, workspace }: { itemId: string; workspace: Workspace }) {
  const { t } = useTranslation('automations')
  const item = useMemoryItem(itemId)
  const title = item.data ? item.data.title || item.data.excerpt.slice(0, 60) : null
  return (
    <Link
      to={paths.memory(workspace.slug, itemId)}
      target="_blank"
      className="inline-flex h-5 max-w-60 items-center gap-1 rounded-xs border border-border-strong bg-surface px-1.5 align-[1px] text-xs font-medium text-fg hover:bg-subtle"
    >
      <Quote aria-hidden className="size-3 shrink-0 text-fg-subtle" />
      <span className="truncate">{title ?? t('test.source')}</span>
    </Link>
  )
}
