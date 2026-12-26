import { ArrowLeftRight, Columns2, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { Kbd } from '@/components/ui/Kbd'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { halves } from './actions'
import { opensBeside, useOpenBeside } from './open'
import { useHalf } from './store'

/** The halves from the command palette: what is open goes beside, and the two of them. */
export function useHalfCommands(): PaletteCommand[] {
  const { t } = useTranslation('beside')
  const half = useHalf()
  const open = useOpenBeside()
  const { pathname, search } = useLocation()
  const group = t('group')
  if (half)
    return [
      {
        id: 'halves-cross',
        label: t('cross'),
        group,
        icon: <Columns2 aria-hidden />,
        hint: <Kbd>F6</Kbd>,
        // The palette gives the keyboard back to this half before it closes.
        onSelect: () => setTimeout(() => halves('cross'), 200),
      },
      {
        id: 'halves-swap',
        label: t('swap'),
        group,
        icon: <ArrowLeftRight aria-hidden />,
        onSelect: () => halves('swap'),
      },
      {
        id: 'halves-close',
        label: t('close'),
        group,
        icon: <X aria-hidden />,
        onSelect: () => halves('close'),
      },
    ]
  if (!open || !opensBeside(pathname)) return []
  return [
    {
      id: 'halves-open',
      label: t('open'),
      group,
      icon: <Columns2 aria-hidden />,
      onSelect: () => open(pathname + search),
    },
  ]
}
