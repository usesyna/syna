import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Schemas } from '@/api/client'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { useKeepFor, useProjectReaders } from './api'

/** Who of the project opens a database: all of them, or some people besides its admins. */
export function KeptFor({
  databaseId,
  access,
  onKept,
}: {
  databaseId: string
  access: Schemas['PageAccessList']
  onKept: () => void
}) {
  const { t } = useTranslation('grants')
  const notify = useToast()
  const saved = access.limited_to ?? null
  const [limited, setLimited] = useState(saved !== null)
  const [chosen, setChosen] = useState<string[]>(saved ?? [])
  const readers = useProjectReaders(databaseId, limited)
  const keep = useKeepFor(databaseId)
  const next = limited ? chosen : null
  const changed =
    JSON.stringify(next && [...next].sort()) !== JSON.stringify(saved && [...saved].sort())
  const admins = new Set(
    access.people
      .filter((one) => one.role === 'owner' || one.role === 'admin')
      .map((one) => one.user_id),
  )
  // Who lost the project since they were chosen is not listed, and is not sent back.
  const people = (readers.data?.people ?? []).filter(
    (one) => one.eligible && !admins.has(one.user_id),
  )
  return (
    <form
      className="grid gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        const listed = new Set(people.map((one) => one.user_id))
        // What is on screen is read again as the readers change: this may be gone by then.
        void keep.mutateAsync(next && next.filter((id) => listed.has(id))).then(
          () => {
            notify({ title: t(limited ? 'kept.done' : 'kept.opened') })
            onKept()
          },
          () => {},
        )
      }}
    >
      <FormField label={t('kept.label')} help={t(limited ? 'kept.someHelp' : 'kept.allHelp')}>
        <Select
          value={limited ? 'some' : 'all'}
          onChange={(event) => setLimited(event.target.value === 'some')}
        >
          <option value="all">{t('kept.all')}</option>
          <option value="some">{t('kept.some')}</option>
        </Select>
      </FormField>
      {limited && readers.isPending ? <Skeleton className="h-9 w-full" /> : null}
      {limited && readers.isError ? <FormAlert>{errorMessage(readers.error)}</FormAlert> : null}
      {limited && readers.data ? (
        people.length ? (
          <div
            role="group"
            aria-label={t('kept.people')}
            className="grid max-h-56 gap-2 overflow-y-auto rounded-md border border-border p-3"
          >
            {people.map((one) => (
              <Checkbox
                key={one.user_id}
                label={one.name}
                checked={chosen.includes(one.user_id)}
                onCheckedChange={(checked) =>
                  setChosen(
                    checked
                      ? [...chosen, one.user_id]
                      : chosen.filter((userId) => userId !== one.user_id),
                  )
                }
              />
            ))}
          </div>
        ) : (
          <p className="text-sm text-fg-muted">{t('kept.nobody')}</p>
        )
      ) : null}
      {keep.isError ? <FormAlert>{errorMessage(keep.error)}</FormAlert> : null}
      {changed ? (
        <div className="flex gap-2">
          <Button
            type="submit"
            size="sm"
            variant="primary"
            loading={keep.isPending}
            disabled={limited && !readers.data}
          >
            {t('save')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => {
              setLimited(saved !== null)
              setChosen(saved ?? [])
              keep.reset()
            }}
          >
            {t('cancel')}
          </Button>
        </div>
      ) : null}
    </form>
  )
}
