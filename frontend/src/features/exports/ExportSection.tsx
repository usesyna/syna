import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { ExportPanel } from './ExportPanel'

/** The export of a workspace or of one project, as a titled section of a settings page. */
export function ExportSection({
  workspaceId,
  project,
}: {
  workspaceId: string
  project?: { id: string; name: string }
}) {
  const { t } = useTranslation('exports')
  const id = useId()
  return (
    <section aria-labelledby={id} className="mt-12 border-t border-border pt-8">
      <h2 id={id} className="font-display text-xl font-semibold tracking-heading">
        {t('section.title')}
      </h2>
      <p className="mt-1 mb-5 text-fg-muted">{t('section.lead')}</p>
      <ExportPanel workspaceId={workspaceId} project={project} />
    </section>
  )
}
