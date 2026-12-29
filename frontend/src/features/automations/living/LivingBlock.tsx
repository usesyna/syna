/*
 * The living block of the page editor (layout in backend pages/document.py):
 * a `livingBlock` node whose nested blocks are what its rule wrote. This module
 * draws its header and states; the nested blocks (a list, a table, callouts:
 * the shape of the answer) are drawn by the editor, with citations working
 * like everywhere else.
 *
 * The editor may draw the block afresh at any change of the page or of the
 * selection, so nothing here holds state of its own (see uiState) and the
 * dialogs live outside the document (LivingBlockDialogs).
 */
import { createReactBlockSpec } from '@blocknote/react'
import { RefreshCw } from 'lucide-react'
import { HoverCard } from 'radix-ui'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useReferences } from '@/features/pages/editor/references'
import { useNow } from '@/features/sources/parts'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { LivingBlock } from '../api'
import { useLivingBlocks, useRunNow } from '../api'
import { automationPaths } from '../paths'
import { MoreMenu, ShapeMenu } from './BlockMenus'
import { livingBlockGuard } from './guard'
import { useBlockUi } from './uiState'
import '../automations.css'
import './living.css'

const STATUSES = ['pending', 'ready', 'empty'] as const
type Status = (typeof STATUSES)[number]

/**
 * What the document says of the block (written by the server, translated here):
 * preparing (waiting for its first answer), pending (emptied: its sources or its
 * page changed audience, waiting for a refresh), ready, empty, or failed (the
 * last refresh failed; what is shown is from before). Blocks written before the
 * attribute existed have none: their status stands in.
 */
const STATES = ['', 'preparing', 'pending', 'ready', 'empty', 'failed'] as const
type State = (typeof STATES)[number]

export function blockPhase(state: State, status: Status): Exclude<State, ''> {
  if (state) return state
  return status === 'pending' ? 'preparing' : status
}

/** A first write that went to a copy moved elsewhere is asked for again after this. */
const LOST_WRITE_MS = 5_000
/** How long a refresh shows as on its way when the rule finds nothing new. */
const REFRESH_MS = 30_000

export const livingBlockSpec = createReactBlockSpec(
  {
    type: 'livingBlock',
    propSchema: {
      ruleId: { default: '' },
      updatedAt: { default: '' },
      sources: { default: '[]' },
      status: { default: 'pending' as Status, values: STATUSES },
      state: { default: '' as State, values: STATES },
      contentHash: { default: '' },
    },
    content: 'none',
  },
  {
    render: function LivingBlockRender({ block }) {
      return (
        <LivingBlockView
          ruleId={block.props.ruleId}
          updatedAt={block.props.updatedAt}
          sources={block.props.sources}
          status={block.props.status}
          state={block.props.state}
        />
      )
    },
  },
  [livingBlockGuard()],
)

/** How long ago within the last day, then the day and the hour. */
export function updateTime(value: string, language: string, now: number): string {
  const recent = now - new Date(value).getTime() < 24 * 60 * 60 * 1000
  return recent ? formatRelative(value, language, now) : formatDateTime(value, language)
}

function sourceCount(value: string): number {
  try {
    const parsed: unknown = JSON.parse(value)
    return Array.isArray(parsed) ? parsed.length : 0
  } catch {
    return 0
  }
}

function LivingBlockView({
  ruleId,
  updatedAt,
  sources,
  status,
  state,
}: {
  ruleId: string
  updatedAt: string
  sources: string
  status: Status
  state: State
}) {
  const { t, i18n } = useTranslation('automations')
  const references = useReferences()
  const notify = useToast()
  const now = useNow(5_000)
  const pageId = references?.pageId ?? ''
  const workspace = references?.workspace
  const canEdit = references?.canEdit ?? false
  const { data: blocks } = useLivingBlocks(pageId, updatedAt, status === 'pending' && canEdit)
  const info = blocks?.find((item) => item.rule_id === ruleId)
  const [ui, setUi] = useBlockUi(ruleId)
  const { mutate: runRule } = useRunNow()
  const { mutate: askRefresh } = useRunNow({
    onError: (error) => {
      setUi({ refresh: null })
      notify({ tone: 'error', title: t('block.refreshFailed'), description: errorMessage(error) })
    },
  })
  // A refresh lasts until the rule writes, or gives up quietly when nothing changed.
  const asked = ui.refresh
  const refreshing =
    asked !== null &&
    now - asked.at < REFRESH_MS &&
    // An empty mark waits for any write made after the request.
    (asked.from === updatedAt || (asked.from === '' && (Date.parse(updatedAt) || 0) < asked.at))

  const phase = blockPhase(state, status)
  // The rule wrote, but not here (the block moved while it was writing): ask once more.
  const generatedAt = info?.generated_at
  const healed = ui.healed
  useEffect(() => {
    if (phase !== 'preparing' || !canEdit || !generatedAt || healed) return
    const timer = setTimeout(() => {
      setUi({ healed: true })
      runRule(ruleId)
    }, LOST_WRITE_MS)
    return () => clearTimeout(timer)
  }, [phase, canEdit, generatedAt, healed, ruleId, runRule, setUi])

  // The block knows the titles of what it cites: its chips show them at once.
  const remember = references?.remember
  const known = references?.known
  useEffect(() => {
    if (!remember || !known) return
    for (const source of info?.sources ?? []) {
      if (source.state === 'available' && source.title && !known(source.item_id)) {
        remember(source.item_id, { title: source.title })
      }
    }
  }, [info, remember, known])

  const refused = ui.refused
  useEffect(() => {
    if (!refused) return
    const timer = setTimeout(() => setUi({ refused: false }), 4_000)
    return () => clearTimeout(timer)
  }, [refused, setUi])

  const refresh = () => {
    setUi({ refresh: { at: Date.now(), from: updatedAt } })
    askRefresh(ruleId)
  }

  const count = sourceCount(sources)
  const title = info?.instruction ?? info?.name ?? null
  const waiting = info?.state === 'waiting_for_model'
  const paused = info?.state === 'paused'
  const off = info?.state === 'disabled'
  // Only a block on its first answer shows work going on: one waiting for a refresh waits for a person.
  const busy = refreshing || (phase === 'preparing' && !waiting && !paused && !off)
  const ruleHref = workspace ? automationPaths.rule(workspace.slug, ruleId) : undefined

  return (
    <div
      className="syna-living group/living grid w-full gap-2 [&_button_svg]:pointer-events-none"
      data-status={status}
      data-state={phase}
      role="group"
      aria-label={info?.action === 'digest' ? t('block.digest') : t('block.label')}
      contentEditable={false}
      suppressContentEditableWarning
    >
      <div className="flex items-start gap-3">
        <div className="grid min-w-0 flex-1 gap-0.5">
          {title ? (
            <div className="font-display text-xl leading-snug font-semibold text-balance text-fg">
              {title}
            </div>
          ) : (
            <Skeleton className="my-1.5 h-4 w-1/2" />
          )}
          <div className="text-xs leading-snug text-fg-subtle" role="status" aria-atomic={false}>
            {busy ? (
              refreshing ? (
                t('block.updating')
              ) : (
                t('block.preparing')
              )
            ) : updatedAt ? (
              <>
                <time dateTime={updatedAt} title={formatDateTime(updatedAt, i18n.language)}>
                  {t(phase === 'empty' ? 'block.checked' : 'block.updated', {
                    time: updateTime(updatedAt, i18n.language, now),
                  })}
                </time>
                {phase === 'empty' || !count ? null : (
                  <>
                    {' · '}
                    <SourcesCount count={count} info={info} workspaceSlug={workspace?.slug} />
                  </>
                )}
              </>
            ) : null}
          </div>
        </div>
        {canEdit && info ? (
          <div className="-mt-0.5 -mr-1 flex shrink-0 items-center">
            <div
              className={cn(
                'flex items-center transition-opacity duration-(--duration-fast) ease-out',
                'opacity-0 group-hover/living:opacity-100 focus-within:opacity-100 pointer-coarse:opacity-100',
                'has-[[data-state=open]]:opacity-100',
              )}
            >
              {info.shape ? (
                <ShapeMenu
                  ruleId={ruleId}
                  shape={info.shape}
                  updatedAt={updatedAt}
                  runs={!(waiting || paused || off)}
                />
              ) : null}
              <MoreMenu
                ruleId={ruleId}
                editable={info.action === 'living_block'}
                ruleHref={ruleHref}
              />
            </div>
            <IconButton
              label={t('block.refresh')}
              icon={<RefreshCw aria-hidden className={cn(busy && 'motion-safe:animate-spin')} />}
              disabled={busy || waiting || paused || off}
              onClick={refresh}
            />
          </div>
        ) : null}
      </div>

      {waiting ? (
        <div className="text-sm text-warning-text">
          {t('block.waiting')}{' '}
          {workspace && isAdminRole(workspace.role) ? (
            <Link
              to={paths.settings(workspace.slug, 'models', 'ws.modelJobs')}
              className="font-semibold underline"
            >
              {t('fix.setUpModel')}
            </Link>
          ) : null}
        </div>
      ) : paused ? (
        <div className="text-sm text-danger-text">
          {t('block.paused')}{' '}
          {ruleHref ? (
            <Link to={ruleHref} className="font-semibold underline">
              {t('block.openRule')}
            </Link>
          ) : null}
        </div>
      ) : off ? (
        <div className="text-sm text-fg-muted">
          {t('block.off')}{' '}
          {ruleHref ? (
            <Link to={ruleHref} className="font-semibold text-secondary-text hover:underline">
              {t('block.openRule')}
            </Link>
          ) : null}
        </div>
      ) : phase === 'pending' ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-fg-muted">
          <span>{t('block.waitingRefresh')}</span>
          {canEdit ? (
            <Button size="xs" onClick={refresh} disabled={busy}>
              {t('block.refreshNow')}
            </Button>
          ) : null}
        </div>
      ) : phase === 'preparing' ? (
        <div aria-busy className="grid gap-3 py-1.5">
          <span className="sr-only">{t('block.preparing')}</span>
          <Skeleton className="w-11/12" />
          <Skeleton className="w-3/4" />
          <Skeleton className="w-5/6" />
        </div>
      ) : phase === 'empty' ? (
        <div className="text-sm text-fg-muted">{t('block.empty')}</div>
      ) : phase === 'failed' ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-warning-text">
          <span>{t('block.failed')}</span>
          {canEdit ? (
            <Button size="xs" onClick={refresh} disabled={busy}>
              {t('block.tryAgain')}
            </Button>
          ) : null}
        </div>
      ) : null}

      {refused ? (
        <div role="status" className="syna-appear text-xs text-fg-muted">
          {canEdit ? t('block.readOnlyHint') : t('block.readOnlyViewer')}
        </div>
      ) : null}
    </div>
  )
}

/** "4 sources", with the sources listed on hover or focus: what it may use, shown. */
function SourcesCount({
  count,
  info,
  workspaceSlug,
}: {
  count: number
  info: LivingBlock | undefined
  workspaceSlug: string | undefined
}) {
  const { t } = useTranslation('automations')
  const label = t('block.fromSources', { count })
  if (!count || !info?.sources.length || !workspaceSlug) return <span>{label}</span>
  return (
    <HoverCard.Root openDelay={200} closeDelay={150}>
      <HoverCard.Trigger asChild>
        <button
          type="button"
          className="cursor-pointer rounded-xs underline decoration-dotted underline-offset-2 hover:text-fg"
        >
          {label}
        </button>
      </HoverCard.Trigger>
      <HoverCard.Portal>
        <HoverCard.Content
          side="bottom"
          align="start"
          sideOffset={6}
          collisionPadding={8}
          className="z-50 w-80 max-w-[calc(100vw-1rem)] rounded-md border border-border-strong bg-raised p-2 text-sm text-fg shadow-pop"
        >
          <p className="px-1.5 pb-1 text-xs font-semibold text-fg-subtle">{t('block.sources')}</p>
          <ul className="grid">
            {info.sources.map((source) => (
              <li key={source.item_id}>
                {source.state === 'available' ? (
                  <Link
                    to={paths.memory(workspaceSlug, source.item_id)}
                    className="block truncate rounded-xs px-1.5 py-1 hover:bg-muted"
                  >
                    {source.title || t('block.untitledSource')}
                  </Link>
                ) : (
                  <span className="block px-1.5 py-1 text-fg-subtle">
                    {source.state === 'restricted' ? t('block.restricted') : t('block.removed')}
                  </span>
                )}
              </li>
            ))}
          </ul>
          <p className="mt-1 border-t border-border px-1.5 pt-1.5 text-xs text-fg-subtle">
            {t('block.honest')}
          </p>
        </HoverCard.Content>
      </HoverCard.Portal>
    </HoverCard.Root>
  )
}
