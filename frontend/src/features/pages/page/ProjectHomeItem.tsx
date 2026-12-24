import { House } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { useChooseProjectHome, useProjectHome } from '@/features/projects/home'
import { useToast } from '@/lib/toast'
import type { PageOut } from '../api'

/** In the menu of a page: open its project on it, or on the overview again. */
export function ProjectHomeItem({
  project,
  page,
}: {
  project: Project
  page: Pick<PageOut, 'id' | 'kind'>
}) {
  const { t } = useTranslation('projects')
  const notify = useToast()
  const offered = isAdminRole(project.role) && (page.kind === 'doc' || page.kind === 'database')
  const home = useProjectHome(offered ? project.id : undefined)
  const choose = useChooseProjectHome(project.id)
  if (!offered || !home.isSuccess) return null
  const chosen = home.data === page.id
  return (
    <DropdownMenuItem
      icon={<House aria-hidden />}
      disabled={choose.isPending}
      onSelect={() =>
        choose.mutate(chosen ? null : page.id, {
          onSuccess: () =>
            notify({
              title: t(chosen ? 'homePage.removed' : 'homePage.chosen', { name: project.name }),
              description: chosen ? undefined : t('homePage.chosenHelp'),
            }),
          onError: (error) =>
            notify({
              tone: 'error',
              title: t('homePage.failed'),
              description: errorMessage(error),
            }),
        })
      }
    >
      {t(chosen ? 'homePage.remove' : 'homePage.choose')}
    </DropdownMenuItem>
  )
}
