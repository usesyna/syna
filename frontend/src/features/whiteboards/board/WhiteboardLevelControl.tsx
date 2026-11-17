import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Level, Workspace } from '@/api/hooks'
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
  return (
    <LevelButton workspace={workspace} levelRank={board.level_rank} canChange={canChange}>
      {(levels, onDone) => (
        <BoardLevelForm workspace={workspace} board={board} levels={levels} onDone={onDone} />
      )}
    </LevelButton>
  )
}

function BoardLevelForm({
  workspace,
  board,
  levels,
  onDone,
}: {
  workspace: Workspace
  board: Whiteboard
  levels: Level[]
  onDone: () => void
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
      floorRank={-Infinity}
      floorKnown={false}
      loading={false}
      rank={rank}
      onRankChange={setRank}
      preview={preview}
      change={change}
      onDone={onDone}
      note={images > 0 ? t('level.images', { count: images }) : null}
    />
  )
}
