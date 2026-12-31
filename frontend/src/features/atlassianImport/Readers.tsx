import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { SearchField } from '@/components/ui/Input'
import { useDebouncedValue } from '@/features/search/api'
import { useReaders } from './api'
import type { Place } from './api'

/** Who could read a space or a project, and who of them has no account here yet. */
export function ReadersDialog({
  importId,
  place,
  onClose,
}: {
  importId: string
  place: Place
  onClose: () => void
}) {
  const { t } = useTranslation('atlassianImport')
  const [query, setQuery] = useState('')
  const readers = useReaders(importId, place.id, useDebouncedValue(query.trim(), 250))
  const people = readers.data?.pages.flatMap((page) => page.items) ?? []
  const total = readers.data?.pages[0]?.total ?? 0
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col">
        <DialogHeader title={t('readers.title', { name: place.name || place.key })} />
        <DialogBody className="min-h-0 overflow-y-auto">
          <DialogDescription>{t('readers.help')}</DialogDescription>
          <SearchField
            label={t('people.find')}
            placeholder={t('people.find')}
            value={query}
            onValueChange={setQuery}
          />
          {readers.isError ? (
            <LoadError
              error={readers.error}
              onRetry={() => void readers.refetch()}
              className="p-0 sm:p-0"
            />
          ) : readers.isPending ? (
            <ListLoading />
          ) : (
            <>
              <p role="status" className="text-sm text-fg-muted">
                {total ? t('people.found', { count: total }) : t('people.nobody')}
              </p>
              <ul className="divide-y divide-border">
                {people.map((person) => (
                  <li key={person.id} className="flex items-center justify-between gap-3 py-2">
                    <span className="min-w-0 text-sm wrap-anywhere">{person.name}</span>
                    {!person.user_id ? (
                      <Badge>{t('readers.without')}</Badge>
                    ) : person.below_level ? (
                      <Badge>{t('readers.below')}</Badge>
                    ) : null}
                  </li>
                ))}
              </ul>
              {readers.hasNextPage ? (
                <div>
                  <Button
                    size="sm"
                    loading={readers.isFetchingNextPage}
                    onClick={() => void readers.fetchNextPage()}
                  >
                    {t('more')}
                  </Button>
                </div>
              ) : null}
            </>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
