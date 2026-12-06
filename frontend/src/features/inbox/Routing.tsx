import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Split, Waypoints } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Workspace } from '@/api/hooks'
import { Count } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { acceptRoutingRule, deleteRoutingRule, useRoutingCounts } from '@/features/sources/api'
import type {
  InboxRouting,
  InboxRoutingCounts,
  InboxRoutingRule,
  UnroutedItem,
} from '@/features/sources/api'
import { sourcePaths } from '@/features/sources/paths'
import {
  RuleSentence,
  SuggestionNote,
  UnroutedTitle,
  WaitingActions,
} from '@/features/sources/Routing'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'

/** A routing decision: an item no rule could file, or a rule into a workspace to accept. */
export type RouteEntry =
  | { kind: 'item'; id: string; workspace: Workspace; item: UnroutedItem; at: string }
  | { kind: 'rule'; id: string; workspace: Workspace; rule: InboxRoutingRule; at: string }

/** The decisions in the workspaces given (all when none is): rules first, then items. */
export function routeEntries(
  data: Pick<InboxRouting, 'items' | 'rules'> | undefined,
  spaces: Workspace[],
  scope?: string,
): RouteEntry[] {
  const byId = new Map(spaces.map((workspace) => [workspace.id, workspace]))
  const entries: RouteEntry[] = []
  for (const rule of data?.rules ?? []) {
    const workspace = byId.get(rule.rule.workspace_id)
    if (workspace && (!scope || workspace.id === scope))
      entries.push({ kind: 'rule', id: rule.rule.id, workspace, rule, at: rule.rule.created_at })
  }
  for (const item of data?.items ?? []) {
    const workspace = byId.get(item.workspace_id)
    if (workspace && (!scope || workspace.id === scope))
      entries.push({ kind: 'item', id: item.id, workspace, item, at: item.created_at })
  }
  return entries
}

/** How many items to sort and rules to accept wait, in a workspace or in all of them. */
export function routingTotals(
  counts: InboxRoutingCounts | undefined,
  scope?: string,
): { items: number; rules: number } {
  const sum = (rows: { workspace_id: string; count: number }[]) =>
    rows.reduce((total, row) => total + (!scope || row.workspace_id === scope ? row.count : 0), 0)
  return { items: sum(counts?.items ?? []), rules: sum(counts?.rules ?? []) }
}

/** How many decisions wait in the workspaces given, for the counts of the shell. */
export function useRoutingCount(enabled: boolean, scope?: string): number {
  const { data } = useRoutingCounts(enabled, 60_000)
  const totals = routingTotals(data, scope)
  return totals.items + totals.rules
}

/** The decisions in the list of the Inbox: rules to accept, then items to sort. */
export function RoutingSection({
  entries,
  totals,
  selected,
  onSelect,
  detail,
  more,
}: {
  entries: RouteEntry[]
  /** How many of each wait in full, beyond the pages shown. */
  totals?: { items: number; rules: number }
  selected: string | undefined
  onSelect: (id: string) => void
  /** On a phone, the detail of the selected entry under its row. */
  detail?: ReactNode
  /** Loads the next page. */
  more?: ReactNode
}) {
  const { t } = useTranslation('inbox')
  const rules = entries.filter((entry) => entry.kind === 'rule')
  const items = entries.filter((entry) => entry.kind === 'item')
  const group = (
    list: RouteEntry[],
    total: number | undefined,
    title: string,
    Icon: typeof Split,
  ) =>
    list.length ? (
      <section className="mt-4">
        <h2 className="mb-1 flex items-center gap-2 px-2 text-xs font-semibold text-fg-muted">
          <Icon aria-hidden className="size-4" />
          {/* No total while the counts are not in: the pages listed are not all there is. */}
          {title} {total === undefined ? null : <Count value={Math.max(total, list.length)} />}
        </h2>
        <ul>
          {list.map((entry) => (
            <li key={entry.id}>
              <RouteRow entry={entry} selected={selected === entry.id} onSelect={onSelect} />
              {selected === entry.id && detail}
            </li>
          ))}
        </ul>
      </section>
    ) : null
  return (
    <>
      {group(rules, totals?.rules, t('routing.decide'), Waypoints)}
      {group(items, totals?.items, t('routing.sort'), Split)}
      {more ? <div className="px-2 pt-2">{more}</div> : null}
    </>
  )
}

function RouteRow({
  entry,
  selected,
  onSelect,
}: {
  entry: RouteEntry
  selected: boolean
  onSelect: (id: string) => void
}) {
  const { t, i18n } = useTranslation('inbox')
  const label = useWorkspaceLabel()
  const Icon = entry.kind === 'rule' ? Waypoints : Split
  const title =
    entry.kind === 'rule'
      ? t('routing.ruleRow', { connection: entry.rule.connection_name ?? t('routing.aSource') })
      : (entry.item.title ?? t('untitled'))
  const source = sourceLabel(entry) ?? t('routing.personalSource')
  return (
    <button
      type="button"
      data-entry={entry.id}
      aria-current={selected || undefined}
      onClick={() => onSelect(entry.id)}
      className={cn(
        'flex w-full items-start gap-2 rounded-sm p-2 text-left hover:bg-subtle focus-visible:shadow-focus',
        selected && 'bg-secondary-soft',
      )}
    >
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />
      <span className="min-w-0">
        <span className="line-clamp-2 text-sm font-medium">{title}</span>
        <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-fg-subtle">
          <WorkspaceMark workspace={entry.workspace} />
          {[label(entry.workspace), source].join(' / ')} · {formatRelative(entry.at, i18n.language)}
        </span>
      </span>
    </button>
  )
}

/** The name of the source; null for someone else's personal one, whose name is theirs. */
function sourceLabel(entry: RouteEntry): string | null {
  return entry.kind === 'rule' ? entry.rule.connection_name : entry.item.connection_name
}

/** The decision itself: where an item might go, or a rule to accept or refuse. */
export function RoutingDetail({ entry, onDone }: { entry: RouteEntry; onDone: () => void }) {
  const { t, i18n } = useTranslation('inbox')
  const label = useWorkspaceLabel()
  return (
    <article className="max-w-3xl break-words p-4 sm:p-8">
      <p className="flex flex-wrap items-center gap-1 text-xs text-fg-muted">
        <WorkspaceMark workspace={entry.workspace} />
        {[
          label(entry.workspace),
          sourceLabel(entry) ?? t('routing.personalSource'),
          formatRelative(entry.at, i18n.language),
        ].join(' · ')}
      </p>
      <h2 className="mt-2 text-balance font-display text-2xl font-semibold">
        {entry.kind === 'rule' ? t('routing.ruleHeading') : t('routing.itemHeading')}
      </h2>
      {entry.kind === 'rule' ? (
        <RuleDecision entry={entry} onDone={onDone} />
      ) : (
        <ItemDecision entry={entry} onDone={onDone} />
      )}
    </article>
  )
}

function ItemDecision({
  entry,
  onDone,
}: {
  entry: RouteEntry & { kind: 'item' }
  onDone: () => void
}) {
  const { t } = useTranslation('inbox')
  const { item, workspace } = entry
  const ruleHref = item.manageable
    ? `${sourcePaths.connection(workspace.slug, item.connection_id)}?tab=routing&from=${item.id}`
    : undefined
  return (
    <>
      <div className="mt-5">
        <UnroutedTitle item={item} />
      </div>
      <p className="mt-2 text-sm text-fg-muted">{t('routing.itemLead')}</p>
      <div className="mt-5 rounded-md bg-subtle p-4">
        <SuggestionNote item={item} />
      </div>
      <div className="mt-5 border-t border-border pt-4">
        <WaitingActions item={item} ruleHref={ruleHref} onFiled={onDone} />
      </div>
      <p className="mt-3 text-xs text-fg-subtle">{t('routing.itemNote')}</p>
    </>
  )
}

function RuleDecision({
  entry,
  onDone,
}: {
  entry: RouteEntry & { kind: 'rule' }
  onDone: () => void
}) {
  const { t } = useTranslation('inbox')
  const notify = useToast()
  const queryClient = useQueryClient()
  const label = useWorkspaceLabel()
  const { rule, hidden } = entry.rule
  const author = entry.rule.author_name ?? t('routing.someone')
  const done = (title: string) => {
    notify({ title })
    void queryClient.invalidateQueries({ queryKey: ['connections'] })
    onDone()
  }
  const failed = (error: Error) => {
    // Changed since it was shown (edited, accepted or refused by someone else): show it
    // again as it is now, for a new decision.
    if (isApiError(error, 409)) {
      notify({ title: t('routing.changed') })
      void queryClient.invalidateQueries({ queryKey: ['connections'] })
      return
    }
    notify({ tone: 'error', title: t('failed'), description: errorMessage(error) })
  }
  // Both decisions are about the rule as shown: its revision goes with them.
  const accept = useMutation({
    mutationFn: () => acceptRoutingRule(rule.connection_id, rule.id, rule.updated_at),
    onSuccess: () => done(t('routing.accepted')),
    onError: failed,
  })
  const refuse = useMutation({
    mutationFn: () =>
      deleteRoutingRule(rule.connection_id, rule.id, {
        revision: rule.updated_at,
        refusing: true,
      }),
    onSuccess: () => done(t('routing.refused')),
    onError: failed,
  })
  const busy = accept.isPending || refuse.isPending
  return (
    <>
      <p className="mt-2 text-sm text-fg-muted">
        {t('routing.ruleLead', {
          author,
          connection: entry.rule.connection_name ?? t('routing.aSource'),
          workspace: label(entry.workspace),
        })}
      </p>
      {/* Beyond the reader's access: refused unread, accepted by someone cleared for it. */}
      {hidden ? (
        <p className="mt-5 rounded-md bg-subtle p-4 text-sm text-fg-muted">
          {t('routing.ruleHidden')}
        </p>
      ) : (
        <div className="mt-5 rounded-md bg-subtle p-4">
          <RuleSentence rule={rule} />
        </div>
      )}
      <ul className="mt-4 grid gap-1.5 text-sm text-fg-muted">
        <li>{t('routing.ruleWaiting', { count: entry.rule.waiting })}</li>
        <li>{t('routing.ruleAccess', { author })}</li>
      </ul>
      <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-border pt-4">
        {hidden ? null : (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => accept.mutate()}>
            {t('routing.accept')}
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => refuse.mutate()}>
          {t('routing.refuse')}
        </Button>
      </div>
      <p className="mt-3 text-xs text-fg-subtle">{t('routing.ruleLater')}</p>
    </>
  )
}
