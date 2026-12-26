import { ArrowLeftRight, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { halves } from './actions'
import { useHalf } from './store'

/** At the end of the top bar of each half: change sides, or leave the room to the other one. */
export function HalfControls() {
  const { t } = useTranslation('beside')
  if (!useHalf()) return null
  return (
    <div className="flex items-center gap-1 border-l border-border pl-1">
      <IconButton
        label={t('swap')}
        icon={<ArrowLeftRight aria-hidden />}
        onClick={() => halves('swap')}
      />
      <IconButton label={t('close')} icon={<X aria-hidden />} onClick={() => halves('close')} />
    </div>
  )
}
