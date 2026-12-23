import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { TypeIcon } from '../components/look'
import { useDatabaseContext } from '../context'
import type { Property } from '../model/types'

type OnPage = NonNullable<Property['on_page']>
const CHOICES: OnPage[] = ['auto', 'highlight', 'always', 'when_filled', 'hidden']

/** The name of a property on the page of a row: a menu of when the pages of the rows show it. */
export function PropertyLabel({
  prop,
  nameId,
}: {
  prop: Property
  /** The id of the name alone, which labels the value beside it. */
  nameId: string
}) {
  const { t } = useTranslation('databases')
  const { actions } = useDatabaseContext()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('onPage.menu', { name: prop.name })}
          className="-ml-1 flex h-7 min-w-0 cursor-pointer items-center gap-1.5 rounded-sm px-1 hover:bg-muted hover:text-fg aria-expanded:bg-muted"
        >
          <TypeIcon type={prop.type} />
          <span id={nameId} className="truncate">
            {prop.name}
          </span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        <DropdownMenuLabel>{t('onPage.title')}</DropdownMenuLabel>
        <MenuPrimitive.RadioGroup
          value={prop.on_page ?? 'auto'}
          onValueChange={(value) => void actions.updateProperty(prop, { on_page: value as OnPage })}
        >
          {CHOICES.map((choice) => (
            <DropdownMenuRadioItem key={choice} value={choice}>
              {t(`onPage.${choice}`)}
            </DropdownMenuRadioItem>
          ))}
        </MenuPrimitive.RadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
