import { Copy, CopyPlus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import type { PageKind } from './api'

/**
 * "Duplicate" in the menu of a page: the page alone, and, when it has something under it, the
 * page with its sub-pages (the rows, for a database). Only docs and databases can be copied.
 */
export function DuplicateItems({
  page,
  onDuplicate,
}: {
  page: { kind: PageKind; has_children?: boolean }
  onDuplicate: (includeSubpages: boolean) => void
}) {
  const { t } = useTranslation('pages')
  if (page.kind !== 'doc' && page.kind !== 'database' && page.kind !== 'html') return null
  return (
    <>
      <DropdownMenuItem icon={<Copy aria-hidden />} onSelect={() => onDuplicate(false)}>
        {t('duplicate.action')}
      </DropdownMenuItem>
      {page.has_children ? (
        <DropdownMenuItem icon={<CopyPlus aria-hidden />} onSelect={() => onDuplicate(true)}>
          {page.kind === 'database' ? t('duplicate.withRows') : t('duplicate.withSubpages')}
        </DropdownMenuItem>
      ) : null}
    </>
  )
}
