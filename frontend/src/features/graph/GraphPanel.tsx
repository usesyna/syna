import { ArrowUpRight, Crosshair, Layers, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Button, IconButton } from '@/components/ui/Button'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { useKindLabel } from './ClusterScene'
import { NodeGlyph } from './NodeMark'
import { Relations } from './Relations'
import { shapeOf } from './model'
import type { GraphNode, ProjectBubble, Relation } from './model'

interface PanelProps {
  open: boolean
  onClose: () => void
}

/** The details of the selected node, beside the graph: what it is, how connected, and where to go. */
export function NodePanel({
  open,
  onClose,
  node,
  isCenter,
  degree,
  degreeIsPartial,
  projectName,
  relations,
  target,
  onExplore,
  onPick,
  foldCount = null,
  onFold,
}: PanelProps & {
  node: GraphNode | null
  isCenter: boolean
  degree: number | null
  /** The degree is only what is in view, not what the whole graph holds. */
  degreeIsPartial: boolean
  projectName: string | null
  relations: Relation[]
  target: string | null
  onExplore: () => void
  onPick: (node: GraphNode) => void
  /** The node is a hub whose leaves are shown one by one: how many can be grouped again. */
  foldCount?: number | null
  onFold?: () => void
}) {
  const { t } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  const personal = workspace.kind === 'personal'
  const levels = useLevels(personal ? undefined : workspace.id).data
  const level =
    node?.level_rank !== null ? levels?.find((item) => item.rank === node?.level_rank) : undefined
  return (
    <DockedPanel
      label={t('panel.label')}
      open={open && node !== null}
      onOpenChange={(next) => !next && onClose()}
    >
      {node ? (
        <div className="flex min-h-0 flex-col">
          <div className="flex items-start gap-3 px-4 pt-4">
            <NodeGlyph shape={shapeOf(node)} icon={node.icon} size={34} />
            <div className="min-w-0 flex-1">
              <h2 className="font-display text-lg leading-snug font-semibold tracking-heading [overflow-wrap:anywhere]">
                {node.label}
              </h2>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
                <span>{t(`shapes.${shapeOf(node)}`)}</span>
                {level ? <LevelTag level={level} plain /> : null}
                {degree !== null ? (
                  <span>
                    {t(degreeIsPartial ? 'panel.degreeShown' : 'panel.degree', { count: degree })}
                  </span>
                ) : null}
              </p>
            </div>
            <IconButton
              label={t('panel.close')}
              icon={<X aria-hidden />}
              className="-mt-1 -mr-1"
              onClick={onClose}
            />
          </div>
          {projectName ? (
            <p className="px-4 pt-2 text-sm text-fg-muted">
              {t('panel.inProject', { name: projectName })}
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2 px-4 pt-3 pb-4">
            {target ? (
              <Button asChild variant="primary" size="sm">
                <Link to={target}>
                  <ArrowUpRight aria-hidden />
                  {t('panel.open')}
                </Link>
              </Button>
            ) : null}
            {isCenter || node.type === 'project' ? null : (
              <Button size="sm" onClick={onExplore}>
                <Crosshair aria-hidden />
                {t('panel.explore')}
              </Button>
            )}
            {foldCount ? (
              <Button size="sm" onClick={onFold}>
                <Layers aria-hidden />
                {t('group.fold', { count: foldCount })}
              </Button>
            ) : null}
            {!target ? (
              <p className="basis-full text-xs text-fg-subtle">{t('panel.noPage')}</p>
            ) : null}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto border-t border-glass-divider px-3 py-3">
            <h3 className="mb-2 px-1.5 text-xs font-semibold tracking-wide text-fg-subtle uppercase">
              {t('panel.connections')}
            </h3>
            {relations.length ? (
              <Relations relations={relations} onPick={onPick} />
            ) : (
              <p className="px-1.5 text-sm text-fg-muted">{t('panel.noConnections')}</p>
            )}
          </div>
        </div>
      ) : null}
    </DockedPanel>
  )
}

/** The details of a project bubble in the overview. */
export function ProjectPanel({
  open,
  onClose,
  bubble,
  slugLink,
  onOpen,
}: PanelProps & {
  bubble: ProjectBubble | null
  slugLink: string | null
  onOpen: () => void
}) {
  const { t, i18n } = useTranslation('graph')
  const kindLabel = useKindLabel()
  return (
    <DockedPanel
      label={t('panel.label')}
      open={open && bubble !== null}
      onOpenChange={(next) => !next && onClose()}
    >
      {bubble ? (
        <div className="flex flex-col gap-4 p-4">
          <div className="flex items-start gap-3">
            <NodeGlyph shape="project" size={34} />
            <div className="min-w-0 flex-1">
              <h2 className="font-display text-lg leading-snug font-semibold tracking-heading [overflow-wrap:anywhere]">
                {bubble.name}
              </h2>
              <p className="mt-0.5 text-xs text-fg-subtle">
                {t('overview.items', {
                  count: bubble.total,
                  formatted: formatNumber(bubble.total, i18n.language),
                })}
              </p>
            </div>
            <IconButton
              label={t('panel.close')}
              icon={<X aria-hidden />}
              className="-mt-1 -mr-1"
              onClick={onClose}
            />
          </div>
          <ul className="grid gap-1 text-sm text-fg-muted">
            {bubble.parts.map((part) => (
              <li key={`${part.type}:${part.kind}`}>
                {kindLabel(part.type, part.kind, part.count)}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" size="sm" onClick={onOpen}>
              <Crosshair aria-hidden />
              {t('panel.showInside')}
            </Button>
            {slugLink ? (
              <Button asChild size="sm">
                <Link to={slugLink}>
                  <ArrowUpRight aria-hidden />
                  {t('panel.openProject')}
                </Link>
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
    </DockedPanel>
  )
}
