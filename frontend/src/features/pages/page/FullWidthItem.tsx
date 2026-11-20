import { MoveHorizontal } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { SwitchItem } from './SwitchItem'

interface FullWidthItemProps {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  /** Said under the row when the server refused the change. */
  failed?: boolean
}

/** The "Full width" switch of the page menu. */
export function FullWidthItem({ checked, onCheckedChange, failed }: FullWidthItemProps) {
  const { t } = useTranslation('pages')
  return (
    <SwitchItem
      icon={<MoveHorizontal aria-hidden />}
      label={t('width.full')}
      checked={checked}
      onCheckedChange={onCheckedChange}
      failed={failed}
      failedMessage={t('width.failed')}
    />
  )
}
