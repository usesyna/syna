import { Shapes } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import { NodeGlyph } from './NodeMark'
import { EDGE_STYLE, EDGE_TYPES } from './model'
import type { EdgeType, NodeShape } from './model'

interface LegendProps {
  shapes: NodeShape[]
  edgeTypes: Set<EdgeType>
  hidden: Set<EdgeType>
  onToggle: (type: EdgeType) => void
}

/**
 * What the forms and the lines mean, behind a button beside the zoom: the drawing
 * gets the room. A line type can be switched off, to read what is left.
 */
export function Legend({ shapes, edgeTypes, hidden, onToggle }: LegendProps) {
  const { t } = useTranslation('graph')
  const present = EDGE_TYPES.filter((type) => edgeTypes.has(type))
  if (shapes.length === 0 && present.length === 0) return null
  return (
    <Popover>
      <PopoverTrigger asChild>
        <IconButton label={t('legend.title')} icon={<Shapes aria-hidden />} />
      </PopoverTrigger>
      <PopoverContent
        side="left"
        align="end"
        role="group"
        aria-label={t('legend.title')}
        className="grid w-auto max-w-72 gap-2 px-3 py-2.5 text-xs text-fg-muted"
        onPointerDown={(event) => event.stopPropagation()}
      >
        <ul className="flex flex-wrap gap-x-3 gap-y-1">
          {shapes.map((shape) => (
            <li key={shape} className="flex items-center gap-1">
              <NodeGlyph shape={shape} size={20} />
              {t(`shapes.${shape}`)}
            </li>
          ))}
        </ul>
        {present.length ? (
          <ul className="grid gap-0.5 border-t border-glass-divider pt-1.5">
            {present.map((type) => {
              const style = EDGE_STYLE[type]
              const off = hidden.has(type)
              return (
                <li key={type}>
                  <button
                    type="button"
                    aria-pressed={!off}
                    aria-label={t('legend.show', { name: t(`edges.${type}`) })}
                    onClick={() => onToggle(type)}
                    className={cn(
                      'flex w-full cursor-pointer items-center gap-2 rounded-xs px-1 py-0.5 text-left transition-opacity',
                      'hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none',
                      off && 'opacity-45',
                    )}
                  >
                    <svg width="34" height="10" aria-hidden className="shrink-0">
                      <line
                        x1="1"
                        y1="5"
                        x2="33"
                        y2="5"
                        stroke="var(--color-fg-subtle)"
                        strokeWidth={style.width}
                        strokeDasharray={style.dash || undefined}
                        strokeLinecap={style.cap}
                      />
                    </svg>
                    <span className={cn(off && 'line-through')}>{t(`edges.${type}`)}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        ) : null}
      </PopoverContent>
    </Popover>
  )
}
