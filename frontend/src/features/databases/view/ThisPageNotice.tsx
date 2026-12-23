import { Info } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useDatabaseContext } from '../context'
import { lacksThisPage } from '../model/filters'
import { useViewControls } from '../viewContext'

/** Why a view filtered by the page it is shown in has no rows here. */
export function ThisPageNotice() {
  const { t } = useTranslation('databases')
  const { database, shownIn = null } = useDatabaseContext()
  const { config } = useViewControls()
  if (!lacksThisPage(config.filter, database.properties, shownIn)) return null
  return (
    <p
      className="mb-2 flex items-start gap-2 rounded-sm bg-subtle px-3 py-2 text-sm text-fg-muted"
      role="status"
    >
      <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
      {t('filter.needsPage')}
    </p>
  )
}
