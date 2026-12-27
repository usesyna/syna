import { ChevronDown, ChevronRight } from 'lucide-react'
import { RadioGroup } from 'radix-ui'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { isPageNode, usePageChildren } from '@/features/pages/api'
import type { PageNode } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'

const TOP = 'top'
const INDENT = 18

interface ParentPickerProps {
  project: Project
  /** The page chosen now; null is the top level of the project. */
  value: string | null
  onChoose: (pageId: string | null) => void
  onClose: () => void
}

/** Pick the page the imported pages go into, or the top level of the project. */
export function ParentPicker({ project, value, onChoose, onClose }: ParentPickerProps) {
  const { t } = useTranslation('imports')
  const [choice, setChoice] = useState(value ?? TOP)

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-120 flex-col">
        <DialogHeader title={t('parent.title')} />
        <DialogBody className="min-h-0 space-y-3 overflow-y-auto">
          <DialogDescription>{t('parent.lead')}</DialogDescription>
          <RadioGroup.Root
            aria-label={t('parent.label')}
            value={choice}
            onValueChange={setChoice}
            className="grid"
          >
            <Option
              value={TOP}
              depth={0}
              icon={
                <Avatar
                  name={project.name}
                  icon={project.icon}
                  size="xs"
                  shape="square"
                  decorative
                />
              }
              label={t('parent.top', { project: project.name })}
            />
            <Pages projectId={project.id} parentId={null} depth={1} />
          </RadioGroup.Root>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('parent.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            disabled={choice === (value ?? TOP)}
            onClick={() => onChoose(choice === TOP ? null : choice)}
          >
            {t('parent.choose')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Pages({
  projectId,
  parentId,
  depth,
}: {
  projectId: string
  parentId: string | null
  depth: number
}) {
  const { t } = useTranslation('imports')
  const children = usePageChildren(projectId, parentId)
  const pad = { paddingLeft: depth * INDENT + 24 }
  if (children.isPending) {
    return (
      <div aria-busy style={pad} className="py-2">
        <span className="sr-only">{t('parent.loading')}</span>
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  if (children.isError) {
    return (
      <p style={pad} className="py-1 text-xs text-danger-text">
        {t('parent.loadFailed')}{' '}
        <button
          type="button"
          className="cursor-pointer font-semibold underline-offset-2 hover:underline"
          onClick={() => void children.refetch()}
        >
          {t('parent.retry')}
        </button>
      </p>
    )
  }
  // Pages go under documents: a whiteboard or a table cannot hold them.
  return children.data
    .filter(isPageNode)
    .filter((page) => page.kind === 'doc')
    .map((page) => <Row key={page.id} page={page} depth={depth} projectId={projectId} />)
}

function Row({ page, depth, projectId }: { page: PageNode; depth: number; projectId: string }) {
  const { t } = useTranslation('imports')
  const [open, setOpen] = useState(false)
  const name = page.title || t('parent.untitled')
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <>
      <Option
        value={page.id}
        depth={depth}
        icon={<PageIcon kind={page.kind} icon={page.icon} className="text-fg-subtle" />}
        label={name}
        toggle={
          page.has_children ? (
            <button
              type="button"
              aria-expanded={open}
              aria-label={t(open ? 'parent.collapse' : 'parent.expand', { name })}
              onClick={() => setOpen(!open)}
              className="grid size-5 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
            >
              <Chevron aria-hidden className="size-3.5" />
            </button>
          ) : (
            <span className="size-5 shrink-0" />
          )
        }
      />
      {open ? <Pages projectId={projectId} parentId={page.id} depth={depth + 1} /> : null}
    </>
  )
}

function Option({
  value,
  depth,
  icon,
  label,
  toggle,
}: {
  value: string
  depth: number
  icon: ReactNode
  label: string
  toggle?: ReactNode
}) {
  return (
    <div
      className="flex items-center gap-1"
      style={{ paddingLeft: Math.max(0, depth - 1) * INDENT }}
    >
      {toggle ?? (depth > 0 ? <span className="size-5 shrink-0" /> : null)}
      <label
        className={cn(
          'flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-md text-fg',
          'hover:bg-subtle has-data-[state=checked]:bg-secondary-soft has-data-[state=checked]:font-semibold',
        )}
      >
        <RadioGroup.Item
          value={value}
          className="grid size-4 shrink-0 cursor-pointer place-items-center rounded-full border-[1.5px] border-border-control bg-surface data-[state=checked]:border-secondary"
        >
          <RadioGroup.Indicator className="size-2 rounded-full bg-secondary" />
        </RadioGroup.Item>
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
      </label>
    </div>
  )
}
