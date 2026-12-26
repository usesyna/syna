import { useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useLevels, useProjects } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Spinner } from '@/components/ui/Spinner'
import { ToolPage } from '@/features/shell/ToolPage'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useNeighbourhood, useOverview } from './api'
import { ClusterScene, bubbleRadius } from './ClusterScene'
import { GraphList } from './GraphList'
import { NodePanel, ProjectPanel } from './GraphPanel'
import { KindFilters } from './KindFilters'
import { boundsOf, layoutBubbles, placeMembers } from './layout'
import type { Point } from './layout'
import { Legend } from './Legend'
import {
  EDGE_TYPES,
  bridgesOf,
  bubblesOf,
  categoryCounts,
  depthsFrom,
  filterGraph,
  groupLeaves,
  neighboursOf,
  relationsOf,
  shapeOf,
  stepTowards,
} from './model'
import type { EdgeType, GraphNode, GroupNode, NodeCategory, NodeShape } from './model'
import { NodeSearch } from './NodeSearch'
import { graphPaths } from './paths'
import { Scene, groupRadius, radiusOf } from './Scene'
import { targetOf } from './targets'
import { useLayout } from './useLayout'
import type { LayoutRequest } from './useLayout'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { Viewport } from './Viewport'

const NO_HUBS: string[] = []
/** On a phone the list starts with the most connected, the rest one tap away. */
const PHONE_LIST = 150

type Mode = 'clusters' | 'project' | 'focus'

/** The graph of what the person can read: projects first, then an item and what surrounds it. */
export function GraphPage() {
  const { t, i18n } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const location = useLocation()
  const [params] = useSearchParams()
  const phone = useMediaQuery(PHONE)
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.kind === 'personal' ? undefined : workspace.id).data
  // In a project's tab the graph starts from the project and stays in the tab.
  const scope = useProjectScope()
  useScopedTitle(t('title'))
  const home = scope
    ? paths.projectTab(workspace.slug, scope.slug, 'graph')
    : graphPaths.home(workspace.slug)
  const nodePath = (id: string) => `${home}?node=${encodeURIComponent(id)}`
  const projectPath = (id: string) => {
    if (!scope) return graphPaths.project(workspace.slug, id)
    if (id === scope.id) return home
    const other = projects.find((project) => project.id === id)
    return other
      ? paths.projectTab(workspace.slug, other.slug, 'graph')
      : graphPaths.project(workspace.slug, id)
  }

  // A project is never a node of its own: its address is its overview.
  const rawNode = params.get('node')
  const projectNode = rawNode?.startsWith('project:') ? rawNode.slice('project:'.length) : null
  const nodeParam = projectNode ? null : rawNode
  const projectParam = scope ? scope.id : (projectNode ?? params.get('project'))
  const depth: 1 | 2 = params.get('depth') === '2' ? 2 : 1
  const mode: Mode = nodeParam ? 'focus' : projectParam ? 'project' : 'clusters'

  const [userHidden, setUserHidden] = useState<Partial<Record<EdgeType, boolean>>>({})
  const overview = useOverview(
    workspace.id,
    mode === 'project' ? projectParam! : '',
    mode !== 'focus',
  )
  const hood = useNeighbourhood(workspace.id, nodeParam, depth)
  const loading = mode === 'focus' ? hood.query.isPending : overview.query.isPending
  const failure = mode === 'focus' ? hood.query.error : overview.query.error

  const rawNodes = mode === 'focus' ? hood.nodes : overview.nodes
  // Every node has a name to show, an untitled one too.
  const allNodes = useMemo(
    () => rawNodes.map((node) => (node.label.trim() ? node : { ...node, label: t('untitled') })),
    [rawNodes, t],
  )
  const allEdges = mode === 'focus' ? hood.edges : overview.edges
  const centerId = mode === 'focus' ? hood.center : null
  const center = allNodes.find((node) => node.id === centerId) ?? null
  // Who wrote what links nearly everything to a few people: out of the way in the wide views, where
  // it would bury the rest, and one switch of the legend away.
  const hiddenEdges = useMemo(() => {
    const hidden = new Set<EdgeType>()
    for (const type of EDGE_TYPES) {
      const byDefault = type === 'authored_by' && (mode !== 'focus' || depth === 2)
      if (userHidden[type] ?? byDefault) hidden.add(type)
    }
    return hidden
  }, [userHidden, mode, depth])
  const [hiddenKinds, setHiddenKinds] = useState<Set<NodeCategory>>(() => new Set())
  // The centre of a neighbourhood stays whatever the filters, and keeps its own leaves in view.
  const keep = useMemo(() => new Set(centerId ? [centerId] : []), [centerId])
  const filtered = useMemo(
    () => filterGraph(allNodes, allEdges, hiddenKinds, hiddenEdges, keep),
    [allNodes, allEdges, hiddenKinds, hiddenEdges, keep],
  )
  const projectName = (id: string | null | undefined) =>
    projects.find((project) => project.id === id)?.name ??
    overview.clusters.find((c) => c.project_id === id)?.project_name ??
    null

  const [hoverId, setHoverId] = useState<string | null>(null)
  const sceneKey = `${mode}:${nodeParam ?? projectParam ?? ''}:${depth}`
  const [choice, setChoice] = useState<{ scene: string; id: string | null }>({
    scene: '',
    id: null,
  })
  const [moved, setMoved] = useState<{ scene: string; points: Record<string, Point> }>({
    scene: '',
    points: {},
  })

  // The leaves of a hub are one node, "62 items from GitHub", until it is opened. The layout is
  // made with every group closed, so that opening one moves nothing else.
  const folded = useMemo(
    () => groupLeaves(filtered.nodes, filtered.edges, { open: keep }),
    [filtered, keep],
  )
  const [opened, setOpened] = useState<{ scene: string; hubs: string[] }>({
    scene: '',
    hubs: NO_HUBS,
  })
  const openHubs = opened.scene === sceneKey ? opened.hubs : NO_HUBS
  const shown = useMemo(
    () => groupLeaves(filtered.nodes, filtered.edges, { open: new Set([...keep, ...openHubs]) }),
    [filtered, keep, openHubs],
  )
  const nodes = shown.nodes
  const edges = shown.edges
  const groupById = useMemo(
    () => new Map(folded.groups.map((group) => [group.id, group])),
    [folded.groups],
  )
  const nodeById = useMemo(() => new Map(allNodes.map((node) => [node.id, node])), [allNodes])
  const radius = useMemo(() => {
    const sizes = new Map<string, number>()
    for (const node of filtered.nodes) sizes.set(node.id, radiusOf(node, centerId))
    for (const group of folded.groups) sizes.set(group.id, groupRadius(group))
    return sizes
  }, [filtered.nodes, folded.groups, centerId])

  const bubbles = useMemo(() => bubblesOf(overview.clusters), [overview.clusters])
  const bridges = useMemo(
    () => bridgesOf(overview.nodes, overview.edges),
    [overview.nodes, overview.edges],
  )

  const request = useMemo<LayoutRequest | null>(() => {
    if (mode === 'clusters') return null
    const items = [
      ...folded.nodes.map((node) => ({
        id: node.id,
        radius: radius.get(node.id) ?? 12,
        group: shapeOf(node),
      })),
      ...folded.groups.map((group) => ({
        id: group.id,
        radius: radius.get(group.id) ?? 16,
        group: group.shape,
      })),
    ]
    if (mode === 'project') return { kind: 'overview', nodes: items, edges: folded.edges }
    if (!centerId) return null
    return { kind: 'neighbourhood', nodes: items, edges: folded.edges, centerId }
  }, [mode, folded, radius, centerId])
  const { points: laid, pending: arranging, failed: unarranged } = useLayout(request, sceneKey)

  const base = useMemo(() => {
    if (mode === 'clusters') {
      return layoutBubbles(
        bubbles.map((bubble) => ({ id: bubble.id, radius: bubbleRadius(bubble) })),
        bridges,
      )
    }
    const points = new Map(laid ?? [])
    // Each opened group spreads its members beyond where it was.
    for (const hubId of [...openHubs].sort()) {
      const group = folded.groups.find((item) => item.hubId === hubId)
      const hub = points.get(hubId)
      const spot = group ? points.get(group.id) : undefined
      if (!group || !hub || !spot) continue
      const placed = placeMembers(
        points,
        (id) => radius.get(id) ?? 12,
        hub,
        spot,
        group.members.map((member) => ({ id: member.id, radius: radius.get(member.id) ?? 12 })),
      )
      points.delete(group.id)
      for (const [id, point] of placed) points.set(id, point)
    }
    return points
  }, [mode, bubbles, bridges, laid, openHubs, folded.groups, radius])

  const at = useMemo(() => {
    const points = new Map(base)
    if (moved.scene === sceneKey) {
      for (const [id, point] of Object.entries(moved.points))
        if (points.has(id)) points.set(id, point)
    }
    return points
  }, [base, moved, sceneKey])

  const bubbleById = new Map(bubbles.map((bubble) => [bubble.id, bubble]))
  const bounds = useMemo(
    () =>
      boundsOf(at, (id) => {
        if (mode !== 'clusters') return (radius.get(id) ?? 12) + 24
        const bubble = bubbles.find((item) => item.id === id)
        return bubble ? bubbleRadius(bubble) : 40
      }),
    [at, mode, radius, bubbles],
  )

  const defaultSelection = mode === 'focus' && !phone ? centerId : null
  const selectedId = choice.scene === sceneKey ? choice.id : defaultSelection
  const select = (id: string | null) => setChoice({ scene: sceneKey, id })
  const selected = (selectedId ? nodeById.get(selectedId) : undefined) ?? null
  const selectedGroup = selectedId ? (groupById.get(selectedId) ?? null) : null
  const selectedBubble =
    mode === 'clusters' && selectedId ? (bubbleById.get(selectedId) ?? null) : null

  // A move to another scene is shown at once, not as a transition: a key pressed right
  // after it must act on the scene it lands on, not on the one being left. The canvas is
  // replaced while that scene loads, and the new one takes the keyboard back.
  const [keyboardMoved, setKeyboardMoved] = useState(false)
  const goTo = (url: string) => void navigate(url, { state: { graph: true }, flushSync: true })
  const exploreNode = (id: string) => goTo(nodePath(id))
  const openProject = (id: string) => goTo(projectPath(id))
  const targetFor = (node: GraphNode) => targetOf(workspace.slug, node, projects)

  /** "62 items from GitHub", "140 rows of Customers"... */
  function groupLabel(group: GroupNode): string {
    const hub = nodeById.get(group.hubId)
    const count = group.members.length
    const kind =
      hub?.type === 'connection'
        ? 'from'
        : hub?.type === 'page' && hub.kind === 'database'
          ? 'rows'
          : hub?.type === 'person'
            ? 'by'
            : 'linked'
    return t(`group.${kind}`, {
      count,
      formatted: formatNumber(count, i18n.language),
      name: hub?.label ?? '',
    })
  }
  const labelOf = (id: string) => {
    const group = groupById.get(id)
    return group ? groupLabel(group) : (nodeById.get(id)?.label ?? '')
  }

  /** Shows the members of a group one by one, and selects its hub, where it can be closed again. */
  function openGroup(id: string) {
    const group = groupById.get(id)
    if (!group) return
    setOpened({ scene: sceneKey, hubs: [...new Set([...openHubs, group.hubId])] })
    select(group.hubId)
  }
  function foldHub(hubId: string) {
    setOpened({ scene: sceneKey, hubs: openHubs.filter((hub) => hub !== hubId) })
    select(hubId)
  }

  // A node found by the search is brought into the middle, its group opened if it was in one.
  const [locate, setLocate] = useState<{ id: string; key: string; scene: string } | null>(null)
  function locateNode(id: string) {
    const group = folded.groupOf.get(id)
    if (group) {
      setOpened({
        scene: sceneKey,
        hubs: [...new Set([...openHubs, group.slice('group:'.length)])],
      })
    }
    select(id)
    setLocate({ id, key: `${id}|${Date.now()}`, scene: sceneKey })
  }
  // Only in the scene it was asked in: another scene is fitted as a whole.
  const located = locate?.scene === sceneKey ? locate : null
  const locatedAt = located ? at.get(located.id) : undefined
  const centerOn = located && locatedAt ? { ...locatedAt, key: located.key } : null

  /** Escape: back to where the person came from in the graph, else one level up. */
  function back() {
    if (selectedId && selectedId !== defaultSelection) return select(defaultSelection)
    if ((location.state as { graph?: boolean } | null)?.graph) return void navigate(-1)
    if (mode === 'focus' && center?.project_id) return openProject(center.project_id)
    if (mode !== 'clusters' && !(scope && mode === 'project')) void navigate(home)
  }

  function move(arrow: 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight') {
    if (mode === 'clusters') {
      const from = selectedId ? at.get(selectedId) : null
      const others = bubbles.filter((bubble) => bubble.id !== selectedId)
      if (!from) return select(bubbles[0]?.id ?? null)
      const next = stepTowards(
        from,
        others.flatMap((b) => (at.has(b.id) ? [{ id: b.id, ...at.get(b.id)! }] : [])),
        arrow,
      )
      if (next) select(next)
      return
    }
    if (!selectedId) {
      const first = [...nodes].sort((a, b) => (b.degree ?? 0) - (a.degree ?? 0))[0]
      return select(first?.id ?? null)
    }
    const from = at.get(selectedId)
    if (!from) return
    const near = neighboursOf(selectedId, edges)
    const candidates = [...near].flatMap((id) => (at.has(id) ? [{ id, ...at.get(id)! }] : []))
    const next = stepTowards(from, candidates, arrow)
    if (next) select(next)
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === ' ' || event.key === 'Enter' || event.key === 'Escape') setKeyboardMoved(true)
    if (event.key.startsWith('Arrow')) {
      event.preventDefault()
      move(event.key as 'ArrowUp')
    } else if ((event.key === 'Enter' || event.key === ' ') && selectedGroup) {
      event.preventDefault()
      openGroup(selectedGroup.id)
    } else if (event.key === 'Enter' && selectedId) {
      event.preventDefault()
      if (mode === 'clusters') openProject(selectedId)
      else if (selected) {
        const target = targetFor(selected)
        if (target) void navigate(target)
      }
    } else if (event.key === ' ' && selectedId) {
      event.preventDefault()
      if (mode === 'clusters') openProject(selectedId)
      else if (selectedId !== centerId) exploreNode(selectedId)
    } else if (event.key === 'Escape') {
      back()
    }
  }

  const relations =
    selectedId && mode !== 'clusters' ? relationsOf(selectedId, allNodes, allEdges) : []
  // What is highlighted with its neighbours: only something drawn, not a node a filter hides.
  const focusCandidate = hoverId ?? (selectedId !== centerId ? selectedId : null)
  const focusId = focusCandidate && at.has(focusCandidate) ? focusCandidate : null
  const highlight = useMemo(() => (focusId ? neighboursOf(focusId, edges) : null), [focusId, edges])

  const depths = useMemo(
    () => (centerId ? depthsFrom(centerId, edges) : new Map<string, number>()),
    [centerId, edges],
  )
  // The labels that show at any zoom: the near ones of a neighbourhood, the hubs of an overview.
  const prominent = useMemo(() => {
    if (mode === 'focus')
      return new Set([...depths].filter(([, hops]) => hops <= 1).map(([id]) => id))
    const hubs = nodes
      .filter((node) => (node.degree ?? 0) >= 3)
      .sort((a, b) => (b.degree ?? 0) - (a.degree ?? 0))
    return new Set(
      hubs.slice(0, Math.max(12, Math.round(nodes.length * 0.03))).map((node) => node.id),
    )
  }, [mode, depths, nodes])

  const shapesPresent = [
    ...new Set([...nodes.map(shapeOf), ...shown.groups.map((group) => group.shape)]),
  ] as NodeShape[]
  const edgeTypesPresent = new Set(allEdges.map((edge) => edge.type))
  const kindCounts = useMemo(() => categoryCounts(allNodes), [allNodes])
  const toggleKind = (category: NodeCategory) =>
    setHiddenKinds((current) => {
      const next = new Set(current)
      if (next.has(category)) next.delete(category)
      else next.add(category)
      return next
    })
  const [phoneAll, setPhoneAll] = useState(false)
  const phoneNodes = useMemo(
    () => [...filtered.nodes].sort((a, b) => (b.degree ?? 0) - (a.degree ?? 0)),
    [filtered.nodes],
  )

  const loaded =
    mode === 'focus'
      ? [...depthsFrom(centerId ?? '', allEdges).values()].filter((hops) => hops === 1).length
      : allNodes.length
  const total = mode === 'focus' ? hood.totalNeighbours : overview.total
  const more = mode === 'focus' ? hood.query : overview.query
  const degree = !selected
    ? null
    : (selected.degree ??
      (selected.id === centerId
        ? hood.totalNeighbours
        : relations.reduce((sum, item) => sum + item.nodes.length, 0)))
  const degreeIsPartial = Boolean(selected && selected.degree === null && selected.id !== centerId)

  const header = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border px-4 py-2.5 sm:px-8">
      <nav
        aria-label={t('crumbs.label')}
        className="flex min-w-0 flex-1 basis-80 items-center gap-1.5 text-sm whitespace-nowrap"
      >
        {mode === 'clusters' ? (
          <>
            <h2 className="sr-only">{t('title')}</h2>
            <p className="whitespace-normal text-fg-muted sm:truncate">{t('overview.hint')}</p>
          </>
        ) : scope && mode === 'project' ? (
          <>
            <h2 className="sr-only">{t('title')}</h2>
            <p className="text-sm whitespace-normal text-fg-muted sm:truncate">
              {t('overview.projectHint')}
            </p>
          </>
        ) : (
          <>
            <Link
              to={home}
              className="shrink-0 rounded-xs font-medium text-fg-muted underline-offset-2 hover:text-fg hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {scope ? scope.name : t('crumbs.all')}
            </Link>
            {mode === 'project' ? (
              <>
                <span aria-hidden className="text-fg-subtle">
                  /
                </span>
                <h2 className="truncate font-semibold">{projectName(projectParam) ?? '…'}</h2>
              </>
            ) : center ? (
              <>
                {center.project_id && center.project_id !== scope?.id ? (
                  <>
                    <span aria-hidden className="text-fg-subtle">
                      /
                    </span>
                    <Link
                      to={projectPath(center.project_id)}
                      className="min-w-0 shrink-[3] truncate rounded-xs font-medium text-fg-muted underline-offset-2 hover:text-fg hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                    >
                      {projectName(center.project_id)}
                    </Link>
                  </>
                ) : null}
                <span aria-hidden className="text-fg-subtle">
                  /
                </span>
                <h2 className="min-w-0 truncate font-semibold">{center.label}</h2>
              </>
            ) : null}
          </>
        )}
      </nav>
      {mode === 'focus' ? (
        <SegmentedControl
          label={t('depth.label')}
          value={String(depth) as '1' | '2'}
          onValueChange={(next) =>
            void navigate(`${nodePath(nodeParam!)}${next === '2' ? '&depth=2' : ''}`, {
              replace: true,
              state: location.state,
            })
          }
          options={[
            { value: '1', label: t('depth.one') },
            { value: '2', label: t('depth.two') },
          ]}
        />
      ) : null}
      <NodeSearch
        onPick={exploreNode}
        local={mode === 'clusters' ? undefined : filtered.nodes}
        onLocate={mode === 'clusters' ? undefined : locateNode}
      />
    </div>
  )

  let body
  if (failure) {
    if (
      isApiError(failure, 404) ||
      (isApiError(failure, 422) && failure.code === 'graph.project_node')
    ) {
      body = (
        <div className="p-6 sm:p-10">
          <EmptyState
            titleAs="h2"
            title={t('error.notFoundTitle')}
            description={t('error.notFoundBody')}
            actions={
              <Button asChild variant="primary">
                <Link to={home}>{t('error.back')}</Link>
              </Button>
            }
          />
        </div>
      )
    } else {
      body = <LoadError error={failure} onRetry={() => void more.refetch()} />
    }
  } else if (loading) {
    body = (
      <div role="status" className="grid flex-1 place-items-center text-fg-subtle">
        <Spinner className="size-5" label />
      </div>
    )
  } else if (mode === 'clusters' && bubbles.length === 0) {
    body = (
      <div className="p-6 sm:p-10">
        <EmptyState
          titleAs="h2"
          title={t('overview.emptyTitle')}
          description={t('overview.emptyBody')}
        />
      </div>
    )
  } else if (phone) {
    body = (
      <div className="min-h-0 flex-1 overflow-y-auto pt-2">
        <GraphList
          bubbles={mode === 'clusters' ? bubbles : null}
          nodes={mode === 'project' ? phoneNodes.slice(0, phoneAll ? undefined : PHONE_LIST) : null}
          center={center}
          relations={center ? relationsOf(center.id, allNodes, allEdges) : []}
          onOpenProject={openProject}
          onPick={(node) => select(node.id)}
        />
        <LoadMore
          show={mode === 'project' && !phoneAll && phoneNodes.length > PHONE_LIST}
          loading={false}
          onMore={() => setPhoneAll(true)}
          label={t('list.showAll', { count: phoneNodes.length })}
          className="px-4 pb-6"
        />
        <LoadMore
          show={
            mode === 'focus'
              ? loaded < total && Boolean(more.hasNextPage)
              : mode === 'project' &&
                (phoneAll || phoneNodes.length <= PHONE_LIST) &&
                loaded < total
          }
          loading={mode === 'focus' ? more.isFetchingNextPage : overview.loadingAll}
          onMore={() => (mode === 'focus' ? void more.fetchNextPage() : overview.showAll())}
          label={mode === 'focus' ? t('neighbours.more') : t('project.all')}
          className="px-4 pb-24"
        />
      </div>
    )
  } else {
    const label =
      mode === 'clusters'
        ? t('canvas.clusters')
        : mode === 'project'
          ? t('canvas.project', { name: projectName(projectParam) ?? '' })
          : t('canvas.focus', { name: center?.label ?? '' })
    body = (
      <Viewport
        label={label}
        bounds={bounds}
        // Fitted again when the graph changes: a new scene, other filters, more nodes loaded.
        fitKey={
          arranging
            ? 'arranging'
            : `${sceneKey}|${[...hiddenKinds].sort().join()}|${[...hiddenEdges].sort().join()}|${allNodes.length}`
        }
        surface={mode === 'clusters' ? 'svg' : 'canvas'}
        insetTop={mode === 'clusters' ? 0 : 64}
        centerOn={centerOn}
        controls={
          mode === 'clusters' ? null : (
            <Legend
              shapes={shapesPresent}
              edgeTypes={edgeTypesPresent}
              hidden={hiddenEdges}
              onToggle={(type) =>
                setUserHidden((current) => ({ ...current, [type]: !hiddenEdges.has(type) }))
              }
            />
          )
        }
        autoFocus={keyboardMoved}
        onKeyDown={onKeyDown}
        onBackgroundClick={() => select(defaultSelection)}
        className="bg-surface bg-[radial-gradient(var(--color-border-strong)_1px,transparent_1px)] bg-size-[26px_26px]"
        overlay={(view) => {
          const hovered = hoverId ? (nodeById.get(hoverId) ?? null) : null
          const hoveredGroup = hoverId ? (groupById.get(hoverId) ?? null) : null
          const point = hoverId ? at.get(hoverId) : null
          const screen = point ? view.toScreen(point.x, point.y) : null
          const level =
            hovered && hovered.level_rank !== null
              ? levels?.find((item) => item.rank === hovered.level_rank)
              : undefined
          return (
            <>
              <div className="pointer-events-none absolute top-3 left-3 flex max-w-[min(40rem,calc(100%-5rem))] flex-col items-start gap-2">
                {mode !== 'clusters' ? (
                  <KindFilters counts={kindCounts} hidden={hiddenKinds} onToggle={toggleKind} />
                ) : null}
                {mode === 'focus' && loaded < total ? (
                  <div className="glass pointer-events-auto flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-3 py-1.5 text-xs text-fg-muted">
                    <span aria-live="polite">
                      {t('neighbours.showing', { shown: loaded, total })}
                    </span>
                    {more.hasNextPage ? (
                      <Button
                        size="xs"
                        loading={more.isFetchingNextPage}
                        onClick={() => void more.fetchNextPage()}
                      >
                        {t('neighbours.more')}
                      </Button>
                    ) : null}
                  </div>
                ) : null}
                {mode === 'project' && loaded < total ? (
                  <div className="glass pointer-events-auto flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-3 py-1.5 text-xs text-fg-muted">
                    <span aria-live="polite">
                      {overview.loadingAll
                        ? t('project.loadingAll', { total: formatNumber(total, i18n.language) })
                        : t('project.ceiling', {
                            shown: formatNumber(loaded, i18n.language),
                            total: formatNumber(total, i18n.language),
                            left: formatNumber(total - loaded, i18n.language),
                          })}
                    </span>
                    <Button
                      size="xs"
                      loading={overview.loadingAll}
                      onClick={() => overview.showAll()}
                    >
                      {t('project.all')}
                    </Button>
                  </div>
                ) : null}
                {arranging ? (
                  <p
                    role="status"
                    className="glass flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs text-fg-muted"
                  >
                    <Spinner className="size-3.5" />
                    {t('arranging', {
                      count: formatNumber(request?.nodes.length ?? 0, i18n.language),
                    })}
                  </p>
                ) : null}
                {unarranged ? (
                  <p role="status" className="glass rounded-lg px-3 py-1.5 text-xs text-fg-muted">
                    {t('arrangeFailed')}
                  </p>
                ) : null}
                {mode !== 'clusters' &&
                !arranging &&
                !unarranged &&
                allNodes.length > 0 &&
                at.size === 0 ? (
                  <p className="glass rounded-lg px-3 py-1.5 text-xs text-fg-muted">
                    {t('filters.empty')}
                  </p>
                ) : null}
                {mode === 'focus' && hood.truncated ? (
                  <p className="glass rounded-lg px-3 py-1.5 text-xs text-fg-muted">
                    {t('neighbours.truncated')}
                  </p>
                ) : null}
              </div>
              {mode !== 'clusters' ? null : (
                // The two lines stack, so that they never run into each other.
                <div className="pointer-events-none absolute bottom-3 left-3 grid max-w-lg gap-0.5 text-xs text-fg-subtle">
                  <p>{t('overview.bridges')}</p>
                  <p
                    aria-hidden
                    className="hidden opacity-0 transition-opacity duration-(--duration-fast) group-focus-visible/canvas:opacity-100 sm:block"
                  >
                    {t('hint')}
                  </p>
                </div>
              )}
              {mode !== 'clusters' ? (
                <p
                  aria-hidden
                  className="pointer-events-none absolute right-16 bottom-4 hidden max-w-md text-right text-xs text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-focus-visible/canvas:opacity-100 sm:block"
                >
                  {t('hint')}
                </p>
              ) : null}
              {(hovered || hoveredGroup) && screen && hoverId ? (
                <div
                  className="glass pointer-events-none absolute z-(--z-float) flex max-w-64 -translate-x-1/2 flex-col gap-1 rounded-lg px-2.5 py-1.5 text-xs"
                  style={{
                    left: screen.x,
                    top: screen.y + (radius.get(hoverId) ?? 12) * view.k + 26,
                  }}
                >
                  <span className="font-semibold text-fg [overflow-wrap:anywhere]">
                    {labelOf(hoverId)}
                  </span>
                  <span className="flex items-center gap-2 text-fg-subtle">
                    {hovered ? t(`shapes.${shapeOf(hovered)}`) : t('group.open')}
                    {level ? <LevelTag level={level} plain /> : null}
                  </span>
                </div>
              ) : null}
              <p className="sr-only" aria-live="polite">
                {selected
                  ? t('announce.selected', {
                      name: selected.label,
                      kind: t(`shapes.${shapeOf(selected)}`),
                    })
                  : selectedBubble
                    ? selectedBubble.name
                    : selectedGroup
                      ? groupLabel(selectedGroup)
                      : ''}
              </p>
            </>
          )
        }}
      >
        {(view) =>
          mode === 'clusters' ? (
            <ClusterScene
              bubbles={bubbles}
              at={at}
              bridges={bridges}
              selectedId={selectedId}
              onSelect={select}
              onOpen={openProject}
            />
          ) : (
            <Scene
              nodes={nodes}
              groups={shown.groups}
              edges={edges}
              at={at}
              view={view}
              centerId={centerId}
              selectedId={selectedId}
              hoverId={hoverId}
              highlight={highlight}
              prominent={prominent}
              labelOf={labelOf}
              onSelect={select}
              onOpenGroup={openGroup}
              onExplore={(id) => (id === centerId ? undefined : exploreNode(id))}
              onHover={setHoverId}
              onMove={(id, point) =>
                setMoved((current) => ({
                  scene: sceneKey,
                  points: { ...(current.scene === sceneKey ? current.points : {}), [id]: point },
                }))
              }
            />
          )
        }
      </Viewport>
    )
  }

  return (
    <ToolPage mode="fixed">
      {header}
      {body}
      <NodePanel
        open={mode !== 'clusters' && selectedId !== null}
        onClose={() => select(null)}
        node={selected}
        isCenter={selected?.id === centerId}
        degree={degree}
        degreeIsPartial={degreeIsPartial}
        projectName={projectName(selected?.project_id)}
        relations={relations}
        target={selected ? targetFor(selected) : null}
        onExplore={() => selected && exploreNode(selected.id)}
        onPick={(node) => (folded.groupOf.has(node.id) ? locateNode(node.id) : select(node.id))}
        foldCount={
          selected && openHubs.includes(selected.id)
            ? (folded.groups.find((group) => group.hubId === selected.id)?.members.length ?? null)
            : null
        }
        onFold={() => selected && foldHub(selected.id)}
      />
      <ProjectPanel
        open={mode === 'clusters' && selectedId !== null}
        onClose={() => select(null)}
        bubble={selectedBubble}
        slugLink={
          selectedBubble
            ? (() => {
                const slug = projects.find((project) => project.id === selectedBubble.id)?.slug
                return slug ? paths.project(workspace.slug, slug) : null
              })()
            : null
        }
        onOpen={() => selectedBubble && openProject(selectedBubble.id)}
      />
    </ToolPage>
  )
}

function LoadMore({
  show,
  loading,
  onMore,
  label,
  className,
}: {
  show: boolean
  loading: boolean
  onMore: () => void
  label: string
  className?: string
}) {
  if (!show) return null
  return (
    <div className={cn(className)}>
      <Button loading={loading} onClick={onMore}>
        {label}
      </Button>
    </div>
  )
}
