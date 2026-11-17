import { FileUp } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { canEditIn } from '@/features/pages/roles'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { importPaths } from './paths'

/** Palette commands to start an import into the project you are in, or the default one. */
export function useImportCommands(
  workspace: Workspace | undefined,
  pathname: string,
): PaletteCommand[] {
  const { t } = useTranslation('imports')
  const { t: tShell } = useTranslation('shell')
  const navigate = useNavigate()
  const projects = useProjects(workspace?.id).data ?? []
  const slug = /\/p\/([^/]+)/.exec(pathname)?.[1]
  const here =
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default)
  if (!workspace || !here || !canEditIn(here)) return []
  return (['notion', 'obsidian'] as const).map((source) => ({
    id: `import-${source}`,
    label: t(`palette.${source}`, { project: here.name }),
    group: tShell('palette.create'),
    icon: <FileUp aria-hidden />,
    keywords: ['import', 'importa', 'markdown', 'zip', 'vault'],
    onSelect: () =>
      void navigate(`${importPaths.start(workspace.slug, here.slug)}?source=${source}`),
  }))
}
