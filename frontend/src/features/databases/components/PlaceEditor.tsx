import { useMutation } from '@tanstack/react-query'
import { MapPin, Search } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useInstance } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Spinner } from '@/components/ui/Spinner'
import { useDatabaseContext } from '../context'
import { searchPlaces } from '../map/api'
import { parsePlace, placeText } from '../model/places'
import type { EditorProps } from './editors'

const result =
  'flex w-full cursor-pointer items-start gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-muted focus-visible:bg-muted focus-visible:outline-none'

/** A place: its name, and where it is once found. Nothing is looked up while typing. */
export function PlaceEditor({ value, initial, onChange, onClose }: EditorProps) {
  const { t, i18n } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const canSearch = Boolean(useInstance().data?.maps?.search)
  const [text, setText] = useState(initial ?? (typeof value === 'string' ? value : ''))
  const written = text.trim()
  const search = useMutation({
    mutationFn: () =>
      searchPlaces(database.id, parsePlace(written)?.name || written, i18n.language),
  })
  const save = (next: string | null) => {
    onChange(next, { close: true })
  }
  const searchable = canSearch && written.length > 1
  return (
    <div className="grid w-80 max-w-[calc(100vw-2rem)] gap-1 p-2">
      <form
        className="flex items-center gap-1"
        onSubmit={(event) => {
          event.preventDefault()
          if (!written) save(null)
          else if (written === value) onClose()
          else if (searchable && parsePlace(written)?.lat === null) search.mutate()
          else save(written)
        }}
      >
        <Input
          autoFocus
          value={text}
          maxLength={330}
          aria-label={t('place.name')}
          placeholder={t('place.placeholder')}
          onChange={(event) => {
            setText(event.target.value)
            search.reset()
          }}
        />
        {canSearch ? (
          <IconButton
            type="button"
            label={t('place.search')}
            disabled={!searchable || search.isPending}
            icon={search.isPending ? <Spinner /> : <Search aria-hidden />}
            onClick={() => search.mutate()}
          />
        ) : null}
      </form>
      {search.isError ? (
        <p role="alert" className="px-2 py-1 text-xs text-danger-text">
          {errorMessage(search.error)}
        </p>
      ) : null}
      {search.data ? (
        search.data.length ? (
          <ul aria-label={t('place.results')}>
            {search.data.map((item) => (
              <li key={`${item.lat},${item.lng}`}>
                <button
                  type="button"
                  className={result}
                  onClick={() => save(placeText(item.name, item.lat, item.lng))}
                >
                  <MapPin aria-hidden className="mt-0.5 size-3.5 shrink-0 text-fg-subtle" />
                  <span className="min-w-0 break-words">{item.name}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-2 py-1 text-sm text-fg-subtle">{t('place.nothing')}</p>
        )
      ) : null}
      {written && written !== value ? (
        <Button size="sm" variant="ghost" className="justify-start" onClick={() => save(written)}>
          <span className="truncate">{t('place.asWritten', { text: written })}</span>
        </Button>
      ) : null}
    </div>
  )
}
