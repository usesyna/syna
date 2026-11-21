import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { canEditIn } from '@/features/pages/roles'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { useWhiteboards } from './api'
import { BoardIcon } from './BoardIcon'
import { whiteboardPaths } from './paths'
import { useWhiteboardCreator } from './useWhiteboardActions'

/** Palette commands of the whiteboards: a new one where you are, and the ones of this project. */
export function useWhiteboardCommands(
  workspace: Workspace | undefined,
  pathname: string,
  paletteOpen: boolean,
): PaletteCommand[] {
  const { t } = useTranslation('whiteboards')
  const navigate = useNavigate()
  const projects = useProjects(workspace?.id).data ?? []
  const creator = useWhiteboardCreator(workspace)
  const slug = /\/p\/([^/]+)/.exec(pathname)?.[1]
  const here =
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default)
  const boards = useWhiteboards(here?.id ?? '', paletteOpen && Boolean(here)).data ?? []

  const commands: PaletteCommand[] = []
  if (!workspace || !here) return commands
  if (canEditIn(here)) {
    commands.push({
      id: 'whiteboard-new',
      label: t('palette.new', { project: here.name }),
      group: t('palette.group'),
      icon: <BoardIcon />,
      keywords: ['new', 'create', 'board', 'draw', 'nuova', 'crea', 'lavagna', 'disegna'],
      onSelect: () => creator.start(here),
    })
  }
  for (const board of boards) {
    commands.push({
      id: `whiteboard-${board.id}`,
      label: board.title || t('untitled'),
      group: t('palette.group'),
      icon: <BoardIcon />,
      keywords: [here.name, t('kind')],
      hint: here.name,
      onSelect: () => void navigate(whiteboardPaths.board(workspace.slug, here.slug, board.id)),
    })
  }
  return commands
}
