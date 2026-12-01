import { TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { useAnnounce } from '../components/Announcer'
import { useCanEditView, useDatabaseContext } from '../context'
import { useViewControls } from '../viewContext'

export function ViewRepairNotice() {
  const { t } = useTranslation('databases')
  const { actions } = useDatabaseContext()
  const canEdit = useCanEditView()
  const { view } = useViewControls()
  const announce = useAnnounce()
  const [repairing, setRepairing] = useState(false)

  if (!view.has_missing_properties) return null

  async function repair() {
    setRepairing(true)
    try {
      const updated = await actions.updateView(view.id, { repair_missing_properties: true })
      if (updated && !updated.has_missing_properties) announce(t('view.repaired'))
    } finally {
      setRepairing(false)
    }
  }

  return (
    <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-sm bg-warning-soft px-3 py-2">
      <p
        className="flex flex-1 basis-auto items-start gap-2 text-sm text-warning-text"
        role="status"
      >
        <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
        {t('view.missingProperties')}
      </p>
      {canEdit ? (
        <Button size="sm" loading={repairing} onClick={() => void repair()}>
          {t('view.repair')}
        </Button>
      ) : null}
    </div>
  )
}
