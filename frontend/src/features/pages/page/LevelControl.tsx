import { ShieldAlert, UserMinus, UserPlus } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Level, Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag, levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { PublicLinkNotice } from '@/features/sharing/PublicLinkNotice'
import { useToast } from '@/lib/toast'
import { useChangeLevel, useLevelPreview, usePage } from '../api'
import type { PageOut } from '../api'

// Past this many names, the rest are counted.
const NAMES_SHOWN = 6

interface LevelControlProps {
  workspace: Workspace
  page: PageOut
  canChange: boolean
}

/** The level of the page, always in view; editors change it from here. */
export function LevelControl({ workspace, page, canChange }: LevelControlProps) {
  return (
    <LevelButton workspace={workspace} levelRank={page.level_rank} canChange={canChange}>
      {(levels, onDone) => (
        <PageLevelForm workspace={workspace} page={page} levels={levels} onDone={onDone} />
      )}
    </LevelButton>
  )
}

/**
 * The level tag of what is open, always in view. Editors click it to open the
 * change dialog, whose content is given by `children`.
 */
export function LevelButton({
  workspace,
  levelRank,
  canChange,
  children,
}: {
  workspace: Workspace
  levelRank: number
  canChange: boolean
  children: (levels: Level[], onDone: () => void) => ReactNode
}) {
  const { t } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const levels = useLevels(workspace.id)
  const [open, setOpen] = useState(false)
  const level = levels.data?.find((item) => item.rank === levelRank)
  if (!level) return <Skeleton className="w-18" />
  if (!canChange) return <LevelTag level={level} className="shrink-0" />
  return (
    <>
      <Tooltip content={t('level.change')}>
        <button
          type="button"
          aria-haspopup="dialog"
          aria-label={t('level.buttonLabel', { level: levelName(level, tCommon) })}
          onClick={() => setOpen(true)}
          className="group/level inline-flex shrink-0 cursor-pointer items-center rounded-xs focus-visible:shadow-focus focus-visible:outline-none"
        >
          <LevelTag level={level} chevron />
        </button>
      </Tooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-125 flex-col">
          {open && levels.data ? children(levels.data, () => setOpen(false)) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

function PageLevelForm({
  workspace,
  page,
  levels,
  onDone,
}: {
  workspace: Workspace
  page: PageOut
  levels: Level[]
  onDone: () => void
}) {
  const { t } = useTranslation('pages')
  const parent = usePage(page.parent_id ?? undefined)
  const [rank, setRank] = useState(page.level_rank)
  const change = useChangeLevel(page.id)
  const preview = useLevelPreview(page.id, rank !== page.level_rank ? rank : null)
  // A page is at least as confidential as the page it is in.
  const floor = page.parent_id ? (parent.data?.level_rank ?? page.level_rank) : -Infinity
  return (
    <LevelForm
      ns="pages"
      workspace={workspace}
      levels={levels}
      currentRank={page.level_rank}
      floorRank={floor}
      floorKnown={!page.parent_id || parent.data !== undefined}
      loading={Boolean(page.parent_id) && parent.isPending}
      rank={rank}
      onRankChange={setRank}
      preview={preview}
      change={change}
      onDone={onDone}
      note={
        preview.data && preview.data.raised_descendants > 0
          ? t('level.raisedDescendants', { count: preview.data.raised_descendants })
          : null
      }
    />
  )
}

/** Who gains and who loses access with a level, as both kinds of content report it. */
export interface AudiencePreview {
  from_rank: number
  to_rank: number
  gained_access: { name: string }[]
  lost_access: { name: string }[]
  /** Those whose name is not for the reader. */
  hidden_people?: number
  /** Pages only: it is published on the web, by its own link or one above it. */
  has_public_link?: boolean
}

interface LevelFormProps<Body> {
  /** Whose strings: both namespaces have the same `level` section. */
  ns: 'pages' | 'whiteboards'
  workspace: Workspace
  levels: Level[]
  currentRank: number
  /** Levels below this one aren't offered (the level of the parent page). */
  floorRank: number
  /** Whether the floor comes from a parent that was read, to explain it. */
  floorKnown: boolean
  loading: boolean
  rank: number
  onRankChange: (rank: number) => void
  preview: { data: AudiencePreview | undefined; isPending: boolean; error: unknown }
  change: {
    mutate: (body: Body, options: { onSuccess: () => void }) => void
    isPending: boolean
    isError: boolean
    error: unknown
  }
  onDone: () => void
  /** One more line under the audience: what else changes level along. */
  note?: ReactNode
}

/** Choose a level, see who gains or loses access, confirm a lowering. */
export function LevelForm<
  Body extends { level_rank: number; confirm_lowering: boolean; dry_run: boolean },
>({
  ns,
  workspace,
  levels,
  currentRank,
  floorRank,
  floorKnown,
  loading,
  rank,
  onRankChange,
  preview,
  change,
  onDone,
  note,
}: LevelFormProps<Body>) {
  const { t } = useTranslation(ns)
  const { t: tPages } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const [understood, setUnderstood] = useState(false)
  const changed = rank !== currentRank
  const lowering = rank < currentRank

  // Nobody assigns a level above their own clearance.
  const choices = levels.filter(
    (level) =>
      (level.rank >= floorRank && level.rank <= workspace.clearance_rank) ||
      level.rank === currentRank,
  )
  const below = floorKnown && levels.some((level) => level.rank < floorRank)
  const floorLevel = levels.find((level) => level.rank === floorRank)
  const chosen = levels.find((level) => level.rank === rank)

  function submit() {
    change.mutate({ level_rank: rank, confirm_lowering: lowering, dry_run: false } as Body, {
      onSuccess: () => {
        notify({ title: t('level.changed', { level: chosen ? levelName(chosen, tCommon) : '' }) })
        onDone()
      },
    })
  }

  return (
    <>
      <DialogHeader title={t('level.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription>{t('level.lead')}</DialogDescription>
        {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
        {loading ? (
          <Skeleton className="h-24" />
        ) : (
          <ChoiceList<string>
            legend={t('level.choose')}
            help={
              below && floorLevel
                ? tPages('level.floor', { level: levelName(floorLevel, tCommon) })
                : undefined
            }
            value={String(rank)}
            onValueChange={(value) => {
              onRankChange(Number(value))
              setUnderstood(false)
            }}
            choices={choices.map((level) => ({
              value: String(level.rank),
              label: (
                <span className="inline-flex items-center gap-2">
                  <LevelTag level={level} />
                  {level.rank === currentRank ? (
                    <span className="text-xs font-normal text-fg-subtle">{t('level.current')}</span>
                  ) : null}
                </span>
              ),
            }))}
          />
        )}
        {changed ? (
          <Audience
            ns={ns}
            preview={preview.data}
            loading={preview.isPending}
            error={preview.error}
          >
            {note}
          </Audience>
        ) : null}
        {changed && preview.data?.has_public_link ? <PublicLinkNotice lowering={lowering} /> : null}
        {changed && lowering && preview.data ? (
          <Checkbox
            checked={understood}
            onCheckedChange={(value) => setUnderstood(value === true)}
            className="items-start text-fg [&>button]:mt-0.5"
            label={
              affected(preview.data)
                ? t('level.confirm', { count: affected(preview.data) })
                : t('level.confirmNobody')
            }
          />
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('level.cancel')}</Button>
        </DialogClose>
        <Button
          variant="primary"
          onClick={submit}
          loading={change.isPending}
          disabled={!changed || !preview.data || (lowering && !understood)}
        >
          {t('level.submit')}
        </Button>
      </DialogFooter>
    </>
  )
}

/** How many people a level lets in or leaves out, those without a name here included. */
function affected(preview: AudiencePreview): number {
  return preview.gained_access.length + preview.lost_access.length + (preview.hidden_people ?? 0)
}

/** Who gains and who loses access with the chosen level: the audience preview. */
function Audience({
  ns,
  preview,
  loading,
  error,
  children,
}: {
  ns: 'pages' | 'whiteboards'
  preview: AudiencePreview | undefined
  loading: boolean
  error: unknown
  children?: ReactNode
}) {
  const { t } = useTranslation(ns)
  if (error) return <FormAlert>{errorMessage(error)}</FormAlert>
  if (loading || !preview) {
    return (
      <div aria-busy className="grid gap-2">
        <span className="sr-only">{t('level.previewLoading')}</span>
        <Skeleton className="w-3/4" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  const lowering = preview.to_rank < preview.from_rank
  const people = lowering ? preview.gained_access : preview.lost_access
  const names = people.map((person) => person.name)
  const shown = names.slice(0, NAMES_SHOWN).join(', ')
  const count = affected(preview)
  const rest = count - Math.min(names.length, NAMES_SHOWN)
  const Icon = lowering ? UserPlus : UserMinus
  return (
    <section
      aria-live="polite"
      className="grid gap-1.5 rounded-md border border-border bg-subtle px-3 py-2.5 text-sm"
    >
      <h3 className="flex items-center gap-2 font-semibold text-fg">
        <Icon aria-hidden className={iconSm} />
        {lowering ? t('level.gain', { count }) : t('level.lose', { count })}
      </h3>
      {names.length ? (
        <p className="text-fg-muted">
          {rest > 0 ? t('level.namesAndMore', { names: shown, count: rest }) : shown}
        </p>
      ) : null}
      {children ? (
        <p className="flex items-start gap-2 text-fg-muted">
          <ShieldAlert aria-hidden className={`${iconSm} mt-0.5 shrink-0`} />
          {children}
        </p>
      ) : null}
    </section>
  )
}
