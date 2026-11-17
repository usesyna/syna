import { ChevronDown, ShieldAlert, UserMinus, UserPlus } from 'lucide-react'
import { useState } from 'react'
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
import type { PageLevelChange, PageOut } from '../api'

// Past this many names, the rest are counted.
const NAMES_SHOWN = 6

interface LevelControlProps {
  workspace: Workspace
  page: PageOut
  canChange: boolean
}

/** The level of the page, always in view; editors change it from here. */
export function LevelControl({ workspace, page, canChange }: LevelControlProps) {
  const { t } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const levels = useLevels(workspace.id)
  const [open, setOpen] = useState(false)
  const level = levels.data?.find((item) => item.rank === page.level_rank)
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
          className="group/level inline-flex shrink-0 cursor-pointer items-center rounded-xs"
        >
          <LevelTag level={level} className="pr-1 group-hover/level:brightness-95" />
          <ChevronDown aria-hidden className="-ml-0.5 size-3 text-fg-subtle" />
        </button>
      </Tooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-125 flex-col">
          {open && levels.data ? (
            <LevelForm
              workspace={workspace}
              page={page}
              levels={levels.data}
              onDone={() => setOpen(false)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

function LevelForm({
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
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const parent = usePage(page.parent_id ?? undefined)
  const [rank, setRank] = useState(page.level_rank)
  const [understood, setUnderstood] = useState(false)
  const change = useChangeLevel(page.id)
  const changed = rank !== page.level_rank
  const preview = useLevelPreview(page.id, changed ? rank : null)
  const lowering = rank < page.level_rank

  // A page is at least as confidential as the page it is in, and nobody
  // assigns a level above their own clearance.
  const floor = page.parent_id ? (parent.data?.level_rank ?? page.level_rank) : -Infinity
  const choices = levels.filter(
    (level) =>
      (level.rank >= floor && level.rank <= workspace.clearance_rank) ||
      level.rank === page.level_rank,
  )
  const below = page.parent_id && parent.data ? levels.some((level) => level.rank < floor) : false
  const parentLevel = levels.find((level) => level.rank === floor)
  const chosen = levels.find((level) => level.rank === rank)

  function submit() {
    change.mutate(
      { level_rank: rank, confirm_lowering: lowering, dry_run: false },
      {
        onSuccess: () => {
          notify({ title: t('level.changed', { level: chosen ? levelName(chosen, tCommon) : '' }) })
          onDone()
        },
      },
    )
  }

  return (
    <>
      <DialogHeader title={t('level.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription>{t('level.lead')}</DialogDescription>
        {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
        {page.parent_id && parent.isPending ? (
          <Skeleton className="h-24" />
        ) : (
          <ChoiceList<string>
            legend={t('level.choose')}
            help={
              below && parentLevel
                ? t('level.floor', { level: levelName(parentLevel, tCommon) })
                : undefined
            }
            value={String(rank)}
            onValueChange={(value) => {
              setRank(Number(value))
              setUnderstood(false)
            }}
            choices={choices.map((level) => ({
              value: String(level.rank),
              label: (
                <span className="inline-flex items-center gap-2">
                  <LevelTag level={level} />
                  {level.rank === page.level_rank ? (
                    <span className="text-xs font-normal text-fg-subtle">{t('level.current')}</span>
                  ) : null}
                </span>
              ),
            }))}
          />
        )}
        {changed ? (
          <Audience preview={preview.data} loading={preview.isPending} error={preview.error} />
        ) : null}
        {changed && preview.data?.has_public_link ? <PublicLinkNotice lowering={lowering} /> : null}
        {changed && lowering && preview.data ? (
          <Checkbox
            checked={understood}
            onCheckedChange={(value) => setUnderstood(value === true)}
            className="items-start text-fg [&>button]:mt-0.5"
            label={
              preview.data.gained_access.length
                ? t('level.confirm', { count: preview.data.gained_access.length })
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

/** Who gains and who loses access with the chosen level: the audience preview. */
function Audience({
  preview,
  loading,
  error,
}: {
  preview: PageLevelChange | undefined
  loading: boolean
  error: unknown
}) {
  const { t } = useTranslation('pages')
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
  const rest = names.length - NAMES_SHOWN
  const Icon = lowering ? UserPlus : UserMinus
  return (
    <section
      aria-live="polite"
      className="grid gap-1.5 rounded-md border border-border bg-subtle px-3 py-2.5 text-sm"
    >
      <h3 className="flex items-center gap-2 font-semibold text-fg">
        <Icon aria-hidden className={iconSm} />
        {lowering
          ? t('level.gain', { count: people.length })
          : t('level.lose', { count: people.length })}
      </h3>
      {names.length ? (
        <p className="text-fg-muted">
          {rest > 0 ? t('level.namesAndMore', { names: shown, count: rest }) : shown}
        </p>
      ) : null}
      {preview.raised_descendants > 0 ? (
        <p className="flex items-start gap-2 text-fg-muted">
          <ShieldAlert aria-hidden className={`${iconSm} mt-0.5 shrink-0`} />
          {t('level.raisedDescendants', { count: preview.raised_descendants })}
        </p>
      ) : null}
    </section>
  )
}
