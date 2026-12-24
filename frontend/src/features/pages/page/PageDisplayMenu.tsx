import { Link2, ListTree, MoveHorizontal, PanelRight, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import {
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from '@/components/ui/DropdownMenu'
import { useToast } from '@/lib/toast'
import { useUpdatePage } from '../api'
import type { PageOut } from '../api'
import { displayChoice, displayOptions, pageDisplayFields, useDisplayName } from './display'
import type { DisplayValue, PageDisplayField } from './display'

const icons = {
  full_width: MoveHorizontal,
  show_subpages: ListTree,
  show_backlinks: Link2,
  page_layout: PanelRight,
}

export function PageDisplayMenu({
  page,
  projectName,
  showWidth,
}: {
  page: PageOut
  projectName?: string
  showWidth: boolean
}) {
  const { t } = useTranslation('pages')
  const nameOf = useDisplayName()
  const update = useUpdatePage()
  const notify = useToast()
  const change = (field: PageDisplayField, value: DisplayValue | null) => {
    if ((page.display_overrides?.[field] ?? null) === value) return
    update.mutate(
      { pageId: page.id, [field]: value },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('display.failed'), description: errorMessage(error) }),
      },
    )
  }

  return (
    <>
      <DropdownMenuLabel>{t('display.title')}</DropdownMenuLabel>
      {pageDisplayFields
        .filter((field) => showWidth || field !== 'full_width')
        // Only the page of a row has properties to place.
        .filter((field) => field !== 'page_layout' || page.display_defaults?.page_layout)
        .map((field) => {
          const Icon = icons[field]
          const override = page.display_overrides?.[field] ?? null
          const { value = true, source = 'workspace' } = page.display_defaults?.[field] ?? {}
          const inherited = nameOf(field, value)
          const origin =
            source === 'project' && projectName
              ? t('display.fromNamedProject', { name: projectName })
              : t(`display.from.${source}`)
          const label = t(`display.${field}.label`)
          const defaultLabel = t(`display.${field}.default`)
          const detail = t('display.inheritedDetail', { value: inherited, origin })
          const current =
            override === null
              ? t(`display.${field}.inherited`, { value: inherited.toLocaleLowerCase() })
              : nameOf(field, override)
          return (
            <DropdownMenuSub key={field}>
              <DropdownMenuSubTrigger
                aria-label={`${label}, ${current}`}
                className="min-w-58"
                icon={<Icon aria-hidden />}
                end={
                  override === null ? (
                    <span className="text-xs">{current}</span>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 text-xs text-fg">
                      <span aria-hidden className="size-1.5 rounded-full bg-secondary" />
                      {current}
                    </span>
                  )
                }
              >
                {label}
              </DropdownMenuSubTrigger>
              <DropdownMenuSubContent aria-label={label}>
                <DropdownMenuRadioGroup value={displayChoice(override)}>
                  <DropdownMenuRadioItem
                    value="inherit"
                    aria-label={`${defaultLabel}, ${detail}`}
                    className="py-1.5"
                    disabled={update.isPending}
                    onSelect={() => change(field, null)}
                  >
                    <span className="block">{defaultLabel}</span>
                    <span className="block text-xs font-normal whitespace-normal text-fg-subtle">
                      {detail}
                    </span>
                  </DropdownMenuRadioItem>
                  {displayOptions(field).map((option) => (
                    <DropdownMenuRadioItem
                      key={String(option)}
                      value={displayChoice(option)}
                      disabled={update.isPending}
                      onSelect={() => change(field, option)}
                    >
                      {nameOf(field, option)}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
                {override !== null ? (
                  <>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      icon={<RotateCcw aria-hidden />}
                      disabled={update.isPending}
                      onSelect={() => change(field, null)}
                    >
                      {t('display.reset')}
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuSubContent>
            </DropdownMenuSub>
          )
        })}
    </>
  )
}
