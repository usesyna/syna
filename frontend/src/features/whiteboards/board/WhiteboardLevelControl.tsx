import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Level, Workspace } from '@/api/hooks'
import { usePage } from '@/features/pages/api'
import { LevelButton, LevelForm } from '@/features/pages/page/LevelControl'
import { useChangeWhiteboardLevel, useWhiteboardLevelPreview } from '../api'
import type { Whiteboard } from '../api'

/** The level of the whiteboard, always in view; editors change it with the same dialog as pages. */
export function WhiteboardLevelControl({
  workspace,
  board,
  canChange,
}: {
  workspace: Workspace
  board: Whiteboard
  canChange: boolean
}) {
  const parent = usePage(board.parent_page_id ?? undefined)
  return (
    <span className="inline-flex min-w-0 shrink-0 items-center gap-2">
      <LevelButton workspace={workspace} levelRank={board.level_rank} canChange={canChange}>
        {(levels, onDone) => (
          <BoardLevelForm
            workspace={workspace}
            board={board}
            levels={levels}
            onDone={onDone}
            floorRank={parent.data?.level_rank ?? -Infinity}
            floorKnown={!board.parent_page_id || parent.data !== undefined}
            loading={Boolean(board.parent_page_id) && parent.isPending}
          />
        )}
      </LevelButton>
    </span>
  )
}

function BoardLevelForm({
  workspace,
  board,
  levels,
  onDone,
  floorRank,
  floorKnown,
  loading,
}: {
  workspace: Workspace
  board: Whiteboard
  levels: Level[]
  onDone: () => void
  /** The level of the page it is nested under: it can't go lower. */
  floorRank: number
  floorKnown: boolean
  loading: boolean
}) {
  const { t } = useTranslation('whiteboards')
  const [rank, setRank] = useState(board.level_rank)
  const change = useChangeWhiteboardLevel(board.id)
  const preview = useWhiteboardLevelPreview(board.id, rank !== board.level_rank ? rank : null)
  const images = preview.data?.images ?? 0
  return (
    <LevelForm
      ns="whiteboards"
      workspace={workspace}
      levels={levels}
      currentRank={board.level_rank}
      floorRank={floorRank}
      floorKnown={floorKnown}
      loading={loading}
      rank={rank}
      onRankChange={setRank}
      preview={preview}
      change={change}
      onDone={onDone}
      note={images > 0 ? t('level.images', { count: images }) : null}
    />
  )
}
