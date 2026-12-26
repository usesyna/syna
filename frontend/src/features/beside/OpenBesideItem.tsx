import { Columns2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { useOpenBeside } from './open'

/** In the menu of a page, a row, a board or a conversation, where two halves fit. */
export function OpenBesideItem({ path }: { path: string }) {
  const { t } = useTranslation('beside')
  const open = useOpenBeside()
  if (!open) return null
  return (
    // The menu gives the keyboard back to its button first.
    <DropdownMenuItem
      icon={<Columns2 aria-hidden />}
      onSelect={() => setTimeout(() => open(path), 50)}
    >
      {t('open')}
    </DropdownMenuItem>
  )
}
