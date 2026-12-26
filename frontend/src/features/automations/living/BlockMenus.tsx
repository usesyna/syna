import { ExternalLink, MoreHorizontal, PenLine, Unlink } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { useToast } from '@/lib/toast'
import type { BlockShape } from '../api'
import { usePendingBlockShape, useSetBlockShape } from '../api'
import { BLOCK_SHAPE_KEYS, BLOCK_SHAPES } from './shapes'
import { openBlockDialog, useBlockUi } from './uiState'

/** Fixes the shape of the answer, or leaves the choice to each refresh. */
export function ShapeMenu({
  ruleId,
  shape,
  updatedAt,
  runs,
}: {
  ruleId: string
  shape: BlockShape
  updatedAt: string
  /** Whether its rule can write now; a paused one keeps the choice for its next run. */
  runs: boolean
}) {
  const { t } = useTranslation('automations')
  const notify = useToast()
  const [ui, setUi] = useBlockUi(ruleId)
  const { mutate } = useSetBlockShape(ruleId)
  // The choice shows at once, and the next one waits for it: two on their way could be
  // saved in the other order.
  const pending = usePendingBlockShape(ruleId)
  const current = pending ?? shape
  const Icon = BLOCK_SHAPES[current]
  const choose = (next: BlockShape) => {
    if (pending || next === current) return
    if (runs) setUi({ refresh: { at: Date.now(), from: updatedAt } })
    mutate(
      { shape: next, run: runs },
      {
        onSuccess: ({ refreshError }) => {
          if (!refreshError) return
          setUi({ refresh: null })
          notify({
            tone: 'error',
            title: t('block.refreshFailed'),
            description: errorMessage(refreshError),
          })
        },
        onError: (error) => {
          setUi({ refresh: null })
          notify({ tone: 'error', title: t('shape.failed'), description: errorMessage(error) })
        },
      },
    )
  }
  return (
    <DropdownMenu
      open={ui.menu === 'shape'}
      onOpenChange={(open) => setUi({ menu: open ? 'shape' : null })}
    >
      <DropdownMenuTrigger asChild>
        <IconButton
          tooltip={false}
          title={t('shape.current', { shape: t(`shape.options.${current}`) })}
          label={t('shape.current', { shape: t(`shape.options.${current}`) })}
          icon={<Icon aria-hidden />}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>{t('shape.label')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={current}
          onValueChange={(next) => choose(next as BlockShape)}
        >
          {BLOCK_SHAPE_KEYS.map((key) => {
            const Glyph = BLOCK_SHAPES[key]
            return (
              <DropdownMenuRadioItem
                key={key}
                value={key}
                disabled={pending !== undefined}
                icon={<Glyph aria-hidden />}
              >
                {t(`shape.options.${key}`)}
              </DropdownMenuRadioItem>
            )
          })}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** What is done to the block more rarely: its question, its rule, and making it plain text. */
export function MoreMenu({
  ruleId,
  editable,
  ruleHref,
}: {
  ruleId: string
  /** Whether the block answers a question of its own, which a digest does not. */
  editable: boolean
  ruleHref: string | undefined
}) {
  const { t } = useTranslation('automations')
  const navigate = useNavigate()
  const [ui, setUi] = useBlockUi(ruleId)
  const { trigger, later, onCloseAutoFocus } = useOpenAfterMenu()
  return (
    <DropdownMenu
      open={ui.menu === 'more'}
      onOpenChange={(open) => setUi({ menu: open ? 'more' : null })}
    >
      <DropdownMenuTrigger asChild>
        <IconButton
          ref={trigger}
          tooltip={false}
          title={t('block.more')}
          label={t('block.more')}
          icon={<MoreHorizontal aria-hidden />}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" onCloseAutoFocus={onCloseAutoFocus}>
        {editable ? (
          <DropdownMenuItem
            icon={<PenLine aria-hidden />}
            onSelect={() => later(() => openBlockDialog({ kind: 'edit', ruleId }))}
          >
            {t('block.editInstruction')}
          </DropdownMenuItem>
        ) : null}
        {ruleHref ? (
          <DropdownMenuItem
            icon={<ExternalLink aria-hidden />}
            onSelect={() => void navigate(ruleHref)}
          >
            {t('block.openRule')}
          </DropdownMenuItem>
        ) : null}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          icon={<Unlink aria-hidden />}
          onSelect={() => later(() => openBlockDialog({ kind: 'detach', ruleId }))}
        >
          {t('block.detach')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
