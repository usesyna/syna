import { CodeXml, FilePlus, Files, FileUp, LockKeyhole, Plus, Table2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { importPaths } from '@/features/imports/paths'
import { useOpenTemplateGallery } from '@/features/pages/templates/galleryContext'
import { usePageActions } from '@/features/pages/usePageActions'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { useWhiteboardActions } from '@/features/whiteboards/useWhiteboardActions'

/** The one place where something new starts in a project. */
export function NewInProject({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('projects')
  const { t: tPages } = useTranslation('pages')
  const navigate = useNavigate()
  const pages = usePageActions(workspace, project)
  const boards = useWhiteboardActions(workspace, project)
  const openGallery = useOpenTemplateGallery()

  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button variant="primary" size="sm" loading={pages.creating || boards.creating}>
          <Plus aria-hidden />
          {t('new.button')}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-52">
        <DropdownMenuItem icon={<FilePlus aria-hidden />} onSelect={() => pages.createPage(null)}>
          {t('new.page')}
        </DropdownMenuItem>
        <DropdownMenuItem
          icon={<Table2 aria-hidden />}
          onSelect={() => openGallery('database', project)}
        >
          {t('new.database')}
        </DropdownMenuItem>
        <DropdownMenuItem icon={<BoardIcon />} onSelect={() => boards.createWhiteboard()}>
          {t('new.whiteboard')}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          icon={<Files aria-hidden />}
          onSelect={() => openGallery('page', project)}
        >
          {t('new.template')}
        </DropdownMenuItem>
        <DropdownMenuItem
          icon={<LockKeyhole aria-hidden />}
          onSelect={() => pages.createPage(null, true)}
        >
          {tPages('privacy.new')}
        </DropdownMenuItem>
        <DropdownMenuItem
          icon={<CodeXml aria-hidden />}
          onSelect={() => pages.createHtmlPage(null)}
        >
          {tPages('html.new')}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          icon={<FileUp aria-hidden />}
          onSelect={() => void navigate(importPaths.start(workspace.slug, project.slug))}
        >
          {t('new.import')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
