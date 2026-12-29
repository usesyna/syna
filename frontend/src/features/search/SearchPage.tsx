import {
  ArrowRight,
  ChevronDown,
  History,
  Lock,
  MessageCircle,
  Search,
  SearchX,
  X,
} from 'lucide-react'
import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import type { KeyboardEvent } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { isAdminRole, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Chip, RemovableChip } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { toggleTabClasses } from '@/components/ui/Tabs'
import { askPaths } from '@/features/ask/paths'
import { scopeOf, scopeParams, scopeRequest, useScopePlaces } from '@/features/ask/scope'
import type { Scope } from '@/features/ask/scope'
import { ScopeIcon, ScopePicker, useScopeName } from '@/features/ask/ScopePicker'
import { isScopeShortcut } from '@/features/ask/shortcut'
import { useSourceName } from '@/features/memories/marks'
import { MemoryDetail } from '@/features/memories/MemoryDetail'
import { DockedPanel } from '@/features/shell/DockedPanel'
import {
  ShellPageContext,
  useCurrentWorkspace,
  usePageTitle,
  useWorkspaceCrumb,
} from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useHeldPhone, usePhone } from '@/lib/layout'
import { useSearch } from './api'
import type { SearchHit, SearchResults } from './api'
import { useTargetLinks } from './links'
import {
  KINDS,
  activeFilters,
  operatorAt,
  parseOperators,
  readSearch,
  searchesAll,
  toQuery,
  withOperators,
  withoutFilters,
  writeSearch,
} from './params'
import type { FilterName, SearchState } from './params'
import { forgetSearch, recentSearches, rememberSearch } from './recent'
import { focusResult, ResultList, ResultSkeleton } from './ResultList'
import { queryWords } from './Snippet'

// Long enough to skip the keystrokes in between, short enough to feel immediate.
const TYPING_MS = 180

// The filters a typed operator can set, all cleared.
const OPERATOR_FILTERS_CLEARED: Partial<SearchState> = {
  kind: undefined,
  source: undefined,
  date: undefined,
  verified: false,
}

export function SearchPage() {
  const { t } = useTranslation('search')
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const [params, setParams] = useSearchParams()
  const state = readSearch(params)
  const selectedId = params.get('item')
  const narrow = usePhone()
  // Opened with room for it, the panel stays when the screen folds.
  const alone = useHeldPhone(Boolean(selectedId))
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLOListElement>(null)
  const [recent, setRecent] = useState(() => recentSearches(workspace.id))
  usePageTitle(state.q ? t('titleFor', { query: state.q }) : t('title'))

  // The field answers every keystroke; the URL, and the search, follow once typing pauses.
  // `synced` is the last query the field and the URL agreed on, `seen` the last one the URL
  // held. A URL that moves to a query neither written here nor shown in the field was
  // changed elsewhere (back button, palette) and refills the field. Waiting for the URL to
  // move keeps the field as typed, trailing space included, while its own write lands.
  const [draft, setDraft] = useState(state.q)
  const [synced, setSynced] = useState(state.q)
  const [seen, setSeen] = useState(state.q)
  if (state.q !== seen) {
    setSeen(state.q)
    setSynced(state.q)
    if (state.q !== synced && state.q !== draft.trim()) setDraft(state.q)
  }
  const update = useCallback(
    (change: Partial<SearchState>, options: { push?: boolean } = {}) => {
      if (change.q !== undefined) setSynced(change.q)
      setParams((current) => writeSearch(current, { ...readSearch(current), ...change }), {
        replace: !options.push,
      })
    },
    [setParams],
  )
  // The router hands `update` the params of its own render: the pause, which fires later,
  // takes the latest one so a filter chosen meanwhile is kept.
  const latestUpdate = useRef(update)
  useLayoutEffect(() => {
    latestUpdate.current = update
  }, [update])
  const typingTimer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(typingTimer.current), [])
  // Where the caret goes when the pause rewrites the field, so typing carries on in place.
  const caretAfter = useRef<{ text: string; at: number } | null>(null)
  useLayoutEffect(() => {
    const input = inputRef.current
    const pending = caretAfter.current
    if (!pending || draft !== pending.text) return
    caretAfter.current = null
    if (input && document.activeElement === input) input.setSelectionRange(pending.at, pending.at)
  }, [draft])
  const type = (value: string, typedAt = value.length) => {
    setDraft(value)
    clearTimeout(typingTimer.current)
    typingTimer.current = setTimeout(() => {
      const input = inputRef.current
      // Navigation (Back) refilled the field meanwhile: the typed text is no longer there.
      if (input && input.value !== value) return
      // The caret may have moved since the text changed (arrow keys, a click): read it now.
      const caret = input?.selectionStart ?? typedAt
      const { q, filters } = parseOperators(value, false, caret)
      if (Object.keys(filters).length) {
        const at = parseOperators(value.slice(0, caret), false, caret).q.length
        caretAfter.current = { text: q, at }
        setDraft(q)
      }
      latestUpdate.current({ q: q.trim(), ...filters })
    }, TYPING_MS)
  }
  /**
   * Narrows or widens the results: words still waiting for the pause go with the change, in
   * one change of the address, as typed now.
   */
  const refine = (change: Partial<SearchState>) => {
    clearTimeout(typingTimer.current)
    const { q, filters } = parseOperators(draft)
    setDraft(q)
    update({ ...filters, ...change, q })
  }
  /**
   * Searches for a value at once: Enter, a recent search, an example, clearing. A recent
   * search or an example (`fresh`) replaces the filters its operators can set, so one left
   * from the previous search does not slip in.
   */
  const commit = (value: string, fresh = false) => {
    clearTimeout(typingTimer.current)
    const { q, filters } = parseOperators(value)
    const reset = fresh ? OPERATOR_FILTERS_CLEARED : {}
    const change = { ...reset, q, ...filters }
    setDraft(q)
    update(change, { push: true })
    if (q) setRecent(rememberSearch(workspace.id, withOperators({ ...state, ...change })))
  }

  // Where the caret is in the field: an operator typed there is offered its values.
  const [caret, setCaret] = useState<number | null>(null)
  const completing = caret === null ? null : operatorAt(draft, caret)
  const complete = (value: string) => {
    if (!completing) return
    clearTimeout(typingTimer.current)
    const typed = `${draft.slice(0, completing.start)}${completing.name}:${value}${draft.slice(completing.end)}`
    const { q, filters } = parseOperators(typed)
    setDraft(q)
    setCaret(null)
    update({ ...filters, q })
    inputRef.current?.focus()
  }

  const [scopeOpen, setScopeOpen] = useState(false)
  const {
    scope,
    places,
    everywhere,
    lost,
    label: scopeLabel,
    allByDefault,
  } = useSearchScope(state, workspace)
  // The workspace of the address leads the breadcrumb only while the search looks there.
  useWorkspaceCrumb(scope !== null && scope.kind !== 'all' && scope.workspace.id === workspace.id)
  // The default goes into the address: a copied link searches the same place, whatever the
  // sidebar of whoever opens it shows.
  const unqualified = !state.all && !state.workspace && !state.project
  useEffect(() => {
    if (!unqualified) return
    const where = allByDefault ? { all: true } : { workspace: workspace.id }
    setParams((current) => writeSearch(current, { ...readSearch(current), ...where }), {
      replace: true,
    })
  }, [unqualified, allByDefault, workspace.id, setParams])
  // Ask Syna takes the question where the search looked.
  const askHref = scope
    ? `${askPaths.question(workspace.slug, state.q)}&${scopeParams(new URLSearchParams(), scope)}`
    : null
  const pickScope = (next: Scope) => {
    // Words still waiting for the pause go with the scope, in one change of the address.
    clearTimeout(typingTimer.current)
    const { q, filters } = parseOperators(draft)
    setDraft(q)
    update(
      {
        q,
        ...filters,
        ...(next.kind === 'all'
          ? { all: true, workspace: undefined, project: undefined }
          : {
              all: false,
              workspace: next.workspace.id,
              project: next.kind === 'project' ? next.project.id : undefined,
            }),
      },
      { push: true },
    )
  }

  // Only once the scope is known: a project is searched together with its own workspace.
  const query = scope ? toQuery(state, scopeRequest(scope)) : null
  const search = useSearch(query)
  const hits = useMemo(() => search.data?.pages.flatMap((page) => page.hits) ?? [], [search.data])
  const first: SearchResults | undefined = search.data?.pages[0]
  const typing = draft.trim() !== state.q
  const stale = search.isPlaceholderData || typing
  const hrefLinks = useTargetLinks(hits.map((hit) => hit.workspace_id))
  const words = useMemo(() => queryWords(state.q), [state.q])

  const remember = () => setRecent(rememberSearch(workspace.id, withOperators(state)))

  const panelHref = (itemId: string) => {
    const next = new URLSearchParams(params)
    next.set('item', itemId)
    return `?${next.toString()}`
  }
  const hrefFor = (hit: SearchHit) => {
    if (!hit.page_id && !hit.whiteboard_id && hit.workspace_id === workspace.id && !narrow)
      return panelHref(hit.item_id)
    return hrefLinks(hit)
  }
  const closePanel = useCallback(() => {
    const id = params.get('item')
    const next = new URLSearchParams(params)
    next.delete('item')
    setParams(next)
    requestAnimationFrame(() => {
      const index = hits.findIndex((hit) => hit.item_id === id)
      focusResult(listRef.current, Math.max(0, index))
    })
  }, [params, setParams, hits])

  // Infinite scroll: the next page loads as the end of the list comes into view.
  const sentinel = useRef<HTMLDivElement>(null)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = search
  useEffect(() => {
    const target = sentinel.current
    if (!target || !hasNextPage) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
          void fetchNextPage()
        }
      },
      { rootMargin: '400px 0px' },
    )
    observer.observe(target)
    return () => observer.disconnect()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, hits.length])

  // "/" puts the keyboard back in the field from anywhere on the page; ⌘/ changes where to search.
  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (isScopeShortcut(event)) {
        event.preventDefault()
        setScopeOpen(true)
        return
      }
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [contenteditable="true"], [role="dialog"]')) {
        return
      }
      event.preventDefault()
      inputRef.current?.focus()
      inputRef.current?.select()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  function onInputKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown' && hits.length) {
      event.preventDefault()
      focusResult(listRef.current, 0)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      commit(draft)
    } else if (event.key === 'Escape' && draft) {
      event.preventDefault()
      commit('')
    }
  }

  const multipleWorkspaces = workspaces.length > 1
  const filters = activeFilters(state)
  const total = first ? first.facets.kinds.reduce((sum, facet) => sum + facet.count, 0) : 0

  const showPanel = Boolean(selectedId) && !alone
  const detail = selectedId ? (
    <MemoryDetail
      key={selectedId}
      itemId={selectedId}
      variant="panel"
      hrefFor={panelHref}
      onClose={closePanel}
      onTrashed={closePanel}
    />
  ) : null

  return (
    <div className="min-w-0">
      {/* The query and its filters stay under the top bar while the results scroll the sheet. */}
      <header className="z-2 border-b border-border bg-surface px-4 pt-4 pb-3 sm:sticky sm:top-0 sm:px-8 sm:pt-6">
        <div className="flex items-center gap-3">
          <label className="relative flex min-w-0 flex-1 items-center gap-3">
            <span className="sr-only">{t('field.label')}</span>
            {search.isFetching && !search.isFetchingNextPage ? (
              <Spinner className="size-5 shrink-0 text-fg-subtle" />
            ) : (
              <Search aria-hidden className="size-5 shrink-0 text-fg-subtle" />
            )}
            <input
              ref={inputRef}
              type="search"
              autoFocus
              enterKeyHint="search"
              autoComplete="off"
              spellCheck={false}
              value={draft}
              placeholder={t('field.placeholder')}
              onChange={(event) => {
                setCaret(event.target.selectionStart)
                type(event.target.value, event.target.selectionStart ?? undefined)
              }}
              onSelect={(event) => setCaret(event.currentTarget.selectionStart)}
              onKeyDown={onInputKeyDown}
              aria-describedby="search-help"
              className="h-11 min-w-0 flex-1 bg-transparent font-display text-2xl font-semibold tracking-heading text-fg outline-none placeholder:font-normal placeholder:text-fg-subtle [&::-webkit-search-cancel-button]:appearance-none"
            />
          </label>
          {draft ? (
            <IconButton
              label={t('field.clear')}
              size="sm"
              icon={<X aria-hidden />}
              onClick={() => {
                commit('')
                inputRef.current?.focus()
              }}
            />
          ) : (
            <Kbd className="hidden sm:inline-flex">/</Kbd>
          )}
        </div>
        <p id="search-help" className="sr-only">
          {t('field.help')}
        </p>
        {completing ? (
          <ul aria-label={t('field.complete')} className="mt-2 flex flex-wrap gap-1.5">
            {completing.values.map((value) => (
              <li key={value}>
                <Chip onClick={() => complete(value)}>
                  <code className="font-mono text-xs">{`${completing.name}:${value}`}</code>
                </Chip>
              </li>
            ))}
          </ul>
        ) : null}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <ScopePicker
            value={scope}
            places={places}
            onChange={pickScope}
            open={scopeOpen}
            onOpenChange={setScopeOpen}
            tooltip={{ content: t('scope.label'), shortcut: `${modKeyLabel()}/` }}
            afterChoose={() => inputRef.current?.focus()}
          >
            <Button
              size="sm"
              aria-label={t('scope.change', { name: scopeLabel })}
              className="max-w-full min-w-0"
            >
              <ScopeIcon scope={scope} />
              <span className="truncate">{scopeLabel}</span>
              <ChevronDown aria-hidden className={cn(iconXs, 'shrink-0 text-fg-subtle')} />
            </Button>
          </ScopePicker>
          {state.q || filters.length ? <FilterChips state={state} onChange={refine} /> : null}
          <span className="ml-auto text-xs text-fg-subtle max-sm:hidden">{t('scope.forThis')}</span>
        </div>
        {state.q || filters.length ? (
          <KindTabs state={state} facets={first?.facets} total={total} onChange={refine} />
        ) : null}
      </header>

      <div aria-live="polite" className="sr-only">
        {first && !stale
          ? hits.length
            ? t('results.announce', { count: total })
            : t('empty.announce')
          : ''}
      </div>

      {/* Only once it is known where the search looked, so that Ask looks there too. */}
      {state.q && askHref ? <AskRow query={state.q} href={askHref} /> : null}

      {lost ? (
        <div className="px-4 py-10 sm:px-8">
          <EmptyState
            icon={Lock}
            titleAs="h2"
            title={t('scope.lost')}
            description={t('scope.lostBody')}
            actions={<Button onClick={() => setScopeOpen(true)}>{t('scope.choose')}</Button>}
          />
        </div>
      ) : !state.q && !draft.trim() ? (
        <FirstUse
          recent={recent}
          onPick={(value) => commit(value, true)}
          onForget={(value) => setRecent(forgetSearch(workspace.id, value))}
        />
      ) : search.isError && !hits.length ? (
        <LoadError error={search.error} onRetry={() => void search.refetch()} />
      ) : !first ? (
        <ResultSkeleton />
      ) : (
        <div
          className={cn(
            'transition-opacity duration-(--duration-base) ease-out motion-reduce:transition-none',
            stale && 'opacity-60',
          )}
        >
          <StatusLine
            results={first}
            total={hits.length ? total : 0}
            settingsHref={
              // The models of the workspace searched, to its admins; a search of every
              // workspace does not say whose model failed.
              scope && scope.kind !== 'all' && isAdminRole(scope.workspace.role)
                ? paths.settings(scope.workspace.slug, 'models', 'ws.modelSearch')
                : undefined
            }
          />
          {hits.length ? (
            <>
              <ResultList
                hits={hits}
                words={words}
                hrefFor={hrefFor}
                selectedId={selectedId}
                showWorkspace={everywhere}
                onOpen={remember}
                inputRef={inputRef}
                listRef={listRef}
              />
              <div
                ref={sentinel}
                className="flex h-16 items-center justify-center gap-2 px-4 text-xs text-fg-subtle"
              >
                {isFetchingNextPage ? (
                  <>
                    <Spinner /> {t('results.loadingMore')}
                  </>
                ) : hasNextPage ? (
                  <Button size="sm" variant="ghost" onClick={() => void fetchNextPage()}>
                    {t('results.loadMore')}
                  </Button>
                ) : (
                  t('results.end')
                )}
              </div>
            </>
          ) : (
            <NoResults
              state={state}
              filters={filters}
              canWiden={multipleWorkspaces && !everywhere}
              onChange={refine}
            />
          )}
        </div>
      )}

      <DockedPanel
        label={t('detail')}
        open={showPanel}
        onOpenChange={(open) => {
          if (!open) closePanel()
        }}
      >
        {detail}
      </DockedPanel>
      {selectedId && alone ? (
        <NarrowRedirect to={paths.memory(workspace.slug, selectedId)} />
      ) : null}
    </div>
  )
}

/**
 * Where the search looks: what the address names, else every workspace the person reads,
 * unless the sidebar shows only one. Null, and lost, when the address names a workspace or
 * project the person does not read.
 */
function useSearchScope(state: SearchState, workspace: Workspace) {
  const { t } = useTranslation('search')
  const allByDefault = useContext(ShellPageContext)?.allWorkspaces === true
  const places = useScopePlaces()
  const name = useScopeName()
  const everywhere = searchesAll(state, allByDefault)
  const here = state.workspace ?? workspace.id
  const scope: Scope | null = everywhere
    ? { kind: 'all' }
    : // A project-only link names no workspace: the project's own one is meant.
      (scopeOf(places, state.project ? state.workspace : here, state.project) ??
      (here === workspace.id && !state.project ? { kind: 'workspace', workspace } : null))
  return {
    scope,
    places,
    everywhere,
    allByDefault,
    lost: scope === null && !places.pending,
    label: scope ? name(scope) : t('scope.lost'),
  }
}

/** Hands the query over to Ask Syna: the one coral thing on the screen. */
function AskRow({ query, href }: { query: string; href: string }) {
  const { t } = useTranslation('search')
  return (
    <div className="px-2 pt-2 sm:px-6">
      <Link
        to={href}
        className="press group/ask flex h-11 items-center gap-3 rounded-md px-2 text-md font-medium text-fg outline-none transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle focus-visible:shadow-focus"
      >
        <span
          aria-hidden
          className="grid size-6 shrink-0 place-items-center rounded-sm bg-accent text-on-accent"
        >
          <MessageCircle className={iconSm} />
        </span>
        <span className="min-w-0 truncate">{t('askAbout', { query })}</span>
        <ArrowRight
          aria-hidden
          className={cn(
            iconSm,
            'ml-auto shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) ease-out group-hover/ask:translate-x-0.5',
          )}
        />
      </Link>
    </div>
  )
}

/** A shared link with ?item= opened on a phone: the memory gets a page of its own there. */
function NarrowRedirect({ to }: { to: string }) {
  const navigate = useNavigate()
  useEffect(() => {
    void navigate(to, { replace: true })
  }, [to, navigate])
  return null
}

/** The type of results shown: every kind, or one. How many of each while none is chosen. */
function KindTabs({
  state,
  facets,
  total,
  onChange,
}: {
  state: SearchState
  facets: SearchResults['facets'] | undefined
  total: number
  onChange: (change: Partial<SearchState>) => void
}) {
  const { t } = useTranslation('search')
  const counts = new Map(facets?.kinds.map((facet) => [facet.value, facet.count]))
  return (
    <div
      role="group"
      aria-label={t('filters.type')}
      className="mt-2 -mb-3 flex gap-5 overflow-x-auto"
    >
      {[undefined, ...KINDS].map((kind) => (
        <button
          key={kind ?? 'all'}
          type="button"
          aria-pressed={state.kind === kind}
          onClick={() => onChange({ kind })}
          className={toggleTabClasses}
        >
          {t(`kinds.${kind ?? 'all'}`)}{' '}
          {facets && !state.kind ? (
            <span className="text-xs font-normal text-fg-subtle tabular-nums">
              {kind ? (counts.get(kind) ?? 0) : total}
            </span>
          ) : null}
        </button>
      ))}
    </div>
  )
}

/** The filters typed or linked besides the type: shown while they narrow, and removable. */
function FilterChips({
  state,
  onChange,
}: {
  state: SearchState
  onChange: (change: Partial<SearchState>) => void
}) {
  const { t } = useTranslation('search')
  const { t: tMemories } = useTranslation('memories')
  const sourceName = useSourceName()
  return (
    <div role="group" aria-label={t('filters.label')} className="flex flex-wrap gap-1.5">
      {state.source ? (
        <RemovableChip onRemove={() => onChange({ source: undefined })}>
          <span className="font-medium opacity-75">{t('filters.source')}</span>
          {sourceName(state.source)}
        </RemovableChip>
      ) : null}
      {state.date ? (
        <RemovableChip onRemove={() => onChange({ date: undefined })}>
          <span className="font-medium opacity-75">{t('filters.date')}</span>
          {t(`dates.${state.date}`)}
        </RemovableChip>
      ) : null}
      <Chip pressed={state.verified} onClick={() => onChange({ verified: !state.verified })}>
        {tMemories('trust.verified')}
      </Chip>
    </div>
  )
}

/** Words only, and that results depend on access: said once, quietly, above the results. */
function StatusLine({
  results,
  total,
  settingsHref,
}: {
  results: SearchResults
  total: number
  /** Where the model of the workspace searched is set up, for its admins. */
  settingsHref?: string
}) {
  const { t } = useTranslation('search')
  return (
    <div className="flex min-h-8 flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-border-strong px-4 pt-3 pb-2 text-xs text-fg-subtle sm:px-8">
      {total ? (
        <span className="font-semibold text-fg-muted tabular-nums">
          {t('results.count', { count: total })}
        </span>
      ) : null}
      <span>{t('results.access')}</span>
      {results.mode === 'text' ? (
        <span className="basis-full sm:basis-auto">
          {results.notice === 'provider_error' ? t('notice.providerError') : t('notice.noModel')}
          {settingsHref ? (
            <>
              {' '}
              <Link to={settingsHref} className="font-semibold text-secondary-text hover:underline">
                {results.notice === 'provider_error'
                  ? t('notice.checkModel')
                  : t('notice.setUpModel')}
              </Link>
            </>
          ) : null}
        </span>
      ) : null}
    </div>
  )
}

const EXAMPLES = ['example1', 'example2', 'example3'] as const

/** Before the first word: what search is for, how to use it, and where the person left off. */
function FirstUse({
  recent,
  onPick,
  onForget,
}: {
  recent: string[]
  onPick: (value: string) => void
  onForget: (value: string) => void
}) {
  const { t } = useTranslation('search')
  return (
    <div className="grid max-w-(--measure) gap-10 px-4 py-10 sm:px-8">
      {recent.length ? (
        <section aria-labelledby="recent-searches">
          <h2 id="recent-searches" className="text-xs font-semibold text-fg-subtle">
            {t('first.recent')}
          </h2>
          <ul className="mt-2 grid">
            {recent.map((value) => (
              <li key={value} className="group/recent flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => onPick(value)}
                  className="flex h-8 min-w-0 flex-1 cursor-pointer items-center gap-2.5 rounded-sm px-2 -ml-2 text-left text-fg transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:bg-subtle focus-visible:outline-none"
                >
                  <History aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
                  <span className="truncate">{value}</span>
                </button>
                <IconButton
                  label={t('first.forget', { query: value })}
                  size="xs"
                  icon={<X aria-hidden className={iconXs} />}
                  onClick={() => onForget(value)}
                  className="opacity-0 group-hover/recent:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
                />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <section aria-labelledby="search-intro">
        <h2
          id="search-intro"
          className="font-display text-xl leading-snug font-semibold tracking-heading"
        >
          {t('first.title')}
        </h2>
        <p className="mt-1 text-fg-muted">{t('first.body')}</p>
        <ul className="mt-4 flex flex-wrap gap-1.5">
          {EXAMPLES.map((key) => (
            <li key={key}>
              <Chip onClick={() => onPick(t(`first.${key}`))}>{t(`first.${key}`)}</Chip>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="search-tips">
        <h2 id="search-tips" className="text-xs font-semibold text-fg-subtle">
          {t('first.tips')}
        </h2>
        <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          {(['phrase', 'exclude', 'either', 'kind', 'source', 'date', 'verified'] as const).map(
            (tip) => (
              <div key={tip} className="contents">
                <dt>
                  <code className="rounded-xs bg-muted px-1.5 py-0.5 font-mono text-xs text-fg">
                    {t(`tips.${tip}Example`)}
                  </code>
                </dt>
                <dd className="text-fg-muted">{t(`tips.${tip}`)}</dd>
              </div>
            ),
          )}
        </dl>
      </section>
    </div>
  )
}

/** Nothing matched: what was searched, which filters narrowed it, and how to widen it. */
function NoResults({
  state,
  filters,
  canWiden,
  onChange,
}: {
  state: SearchState
  filters: FilterName[]
  /** Not every workspace was searched, and there are others. */
  canWiden: boolean
  onChange: (change: Partial<SearchState>) => void
}) {
  const { t } = useTranslation('search')
  return (
    <div className="px-4 py-10 sm:px-8">
      <EmptyState
        icon={SearchX}
        titleAs="h2"
        title={
          <Trans
            t={t}
            i18nKey="empty.title"
            values={{ query: state.q }}
            components={{ q: <q className="text-fg" /> }}
          />
        }
        description={
          filters.length ? t('empty.withFilters', { count: filters.length }) : t('empty.body')
        }
        actions={
          <>
            {filters.length ? (
              <Button variant="primary" onClick={() => onChange(withoutFilters(state))}>
                {t('empty.clearFilters')}
              </Button>
            ) : null}
            {canWiden ? (
              <Button
                onClick={() => onChange({ all: true, workspace: undefined, project: undefined })}
              >
                {t('empty.searchAll')}
              </Button>
            ) : null}
          </>
        }
      />
      {filters.length ? (
        <ul className="mt-4 flex flex-wrap gap-1.5" aria-label={t('empty.activeFilters')}>
          {filters.map((name) => (
            <li key={name}>
              <Chip onClick={() => onChange({ [name]: name === 'verified' ? false : undefined })}>
                {t(`filters.${name}`)}
                <X aria-hidden className={iconXs} />
                <span className="sr-only">{t('empty.removeFilter')}</span>
              </Chip>
            </li>
          ))}
        </ul>
      ) : null}
      <p className="mt-6 text-sm text-fg-subtle">{t('results.access')}</p>
    </div>
  )
}
