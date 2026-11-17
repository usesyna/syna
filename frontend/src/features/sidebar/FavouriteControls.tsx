import { Star, StarOff } from 'lucide-react'
import { createContext, useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { cn } from '@/lib/cn'
import type { FavouriteRef } from './favourites'
import type { FavouriteActions } from './favouritesApi'

const FavouritesContext = createContext<FavouriteActions | null>(null)

/**
 * The person's favourites in the current workspace (from `useFavouriteActions`, once,
 * in the shell), for every row and control in it. Null where there are none: a guest.
 */
export const FavouritesProvider = FavouritesContext.Provider

/** Null outside the shell (tests, previews) and for guests: nothing offers favourites then. */
export function useFavouriteControls(): FavouriteActions | null {
  return useContext(FavouritesContext)
}

/** "Add to favourites" or "Remove from favourites", for the "…" menu of a sidebar row. */
export function FavouriteMenuItem({ target, name }: { target: FavouriteRef; name: string }) {
  const { t } = useTranslation('sidebar')
  const favourites = useFavouriteControls()
  if (!favourites?.list) return null
  const on = favourites.isFavourite(target)
  return (
    <DropdownMenuItem
      icon={on ? <StarOff aria-hidden /> : <Star aria-hidden />}
      onSelect={() => favourites.toggle(target, name)}
    >
      {t(on ? 'favourites.remove' : 'favourites.add')}
    </DropdownMenuItem>
  )
}

/** The star of the top bar, for the thing on screen: filled while it is a favourite. */
export function FavouriteStar({ target, name }: { target: FavouriteRef | null; name: string }) {
  const { t } = useTranslation('sidebar')
  const favourites = useFavouriteControls()
  if (!target || !favourites?.list) return null
  const on = favourites.isFavourite(target)
  return (
    <IconButton
      label={t(on ? 'favourites.remove' : 'favourites.add')}
      icon={
        <Star
          aria-hidden
          className={cn(on && 'fill-current text-secondary-text')}
          strokeWidth={on ? 1.75 : undefined}
        />
      }
      onClick={() => favourites.toggle(target, name)}
    />
  )
}

/** The palette's way to star or unstar the thing on screen. */
export function useFavouriteCommand(
  favourites: FavouriteActions | null,
  target: FavouriteRef | null,
  name: string,
): PaletteCommand | null {
  const { t } = useTranslation('sidebar')
  if (!target || !favourites?.list) return null
  const on = favourites.isFavourite(target)
  return {
    id: 'favourite-toggle',
    label: t(on ? 'favourites.removeThis' : 'favourites.addThis', { name }),
    group: t('favourites.title'),
    icon: on ? <StarOff aria-hidden /> : <Star aria-hidden />,
    keywords: ['favourite', 'favorite', 'star', 'pin', 'preferiti', 'stella'],
    onSelect: () => favourites.toggle(target, name),
  }
}
