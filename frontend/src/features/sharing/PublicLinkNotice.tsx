import { Globe } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Callout } from '@/components/ui/Callout'

/** In the level dialog of a public page: what the change does to its public link. */
export function PublicLinkNotice({ lowering }: { lowering: boolean }) {
  const { t } = useTranslation('sharing')
  return (
    <Callout tone="warning" icon={<Globe aria-hidden />}>
      {lowering ? t('levelWarning.lower') : t('levelWarning.raise')}
    </Callout>
  )
}
