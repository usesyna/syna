import { Link2, ListTree } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { SwitchItem } from './SwitchItem'

interface SectionItemProps {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  /** Said under the row when the server refused the change. */
  failed?: boolean
}

/** The "Show sub-pages" switch of the page menu: the list of sub-pages under the text. */
export function SubpagesItem({ checked, onCheckedChange, failed }: SectionItemProps) {
  const { t } = useTranslation('pages')
  return (
    <SwitchItem
      icon={<ListTree aria-hidden />}
      label={t('sections.showSubpages')}
      checked={checked}
      onCheckedChange={onCheckedChange}
      failed={failed}
      failedMessage={t('sections.failed')}
    />
  )
}

/** The "Show backlinks" switch of the page menu: the list of pages that link here. */
export function BacklinksItem({ checked, onCheckedChange, failed }: SectionItemProps) {
  const { t } = useTranslation('pages')
  return (
    <SwitchItem
      icon={<Link2 aria-hidden />}
      label={t('sections.showBacklinks')}
      checked={checked}
      onCheckedChange={onCheckedChange}
      failed={failed}
      failedMessage={t('sections.failed')}
    />
  )
}
