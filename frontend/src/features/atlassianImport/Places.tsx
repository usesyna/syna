import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useDefaultProject, useLevels } from '@/api/hooks'
import type { Level, Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { SearchField, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import type { Choices, Place, PlaceChoice } from './api'
import { headingClasses, isUntold, SEARCHED, willRead } from './model'
import type { Shown } from './model'
import { ReadersDialog } from './Readers'

const PAGE = 50

const needsLook = (place: Place) => place.untold || place.nobody > 0 || !willRead(place)

type Show = 'all' | 'chosen' | 'out' | 'look'
const SHOWS: Record<Show, (place: Place) => boolean> = {
  all: () => true,
  chosen: (place) => Boolean(place.choice),
  out: (place) => !place.choice,
  look: needsLook,
}

/** The spaces or the projects: which come in, at which level, and who will read each. */
export function Places({
  importId,
  product,
  places,
  workspace,
  onChoose,
}: {
  importId: string
  product: 'confluence' | 'jira'
  places: Shown[]
  workspace: Workspace
  onChoose: (places: NonNullable<Choices['places']>) => void
}) {
  const { t } = useTranslation('atlassianImport')
  const { t: tCommon } = useTranslation()
  const id = useId()
  const levels = useLevels(workspace.id)
  const general = useDefaultProject(workspace.id)
  const [query, setQuery] = useState('')
  const [show, setShow] = useState<Show>('all')
  const [limit, setLimit] = useState(PAGE)
  const [reading, setReading] = useState<Place | null>(null)
  const allowed = (levels.data ?? []).filter((level) => level.rank <= workspace.clearance_rank)
  const start = Math.min(general?.default_level_rank ?? 0, workspace.clearance_rank)
  const words = query.trim().toLocaleLowerCase()
  const found = places.filter(
    (place) =>
      SHOWS[show](place) && `${place.name} ${place.key}`.toLocaleLowerCase().includes(words),
  )
  const on = found.filter((place) => place.choice).length
  // A project already here keeps the level it has.
  const levelled = found.filter((place) => place.choice && !place.earlier)
  const same = new Set(levelled.map((place) => place.choice!.level_rank)).size === 1
  const pick = (place: Place): PlaceChoice =>
    place.choice ?? {
      name: place.name.slice(0, 120) || place.key,
      level_rank: start,
      open: null,
    }
  return (
    <section aria-labelledby={id} className="grid gap-3">
      <div className="grid gap-1">
        <h2 id={id} className={headingClasses}>
          {t(`review.places.title.${product}`)}
        </h2>
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t(`review.places.help.${product}`)} {t('review.places.rule')}
        </p>
      </div>
      {places.length > SEARCHED ? (
        <div className="flex flex-wrap items-center gap-2">
          <SearchField
            label={t(`review.places.find.${product}`)}
            placeholder={t(`review.places.find.${product}`)}
            value={query}
            onValueChange={(value) => {
              setQuery(value)
              setLimit(PAGE)
            }}
            className="w-full sm:w-72"
          />
          <SegmentedControl
            label={t('review.places.show')}
            value={show}
            onValueChange={(value) => {
              setShow(value)
              setLimit(PAGE)
            }}
            options={(Object.keys(SHOWS) as Show[]).map((value) => ({
              value,
              label: t(`review.places.shows.${value}`, {
                count: places.filter(SHOWS[value]).length,
              }),
            }))}
          />
        </div>
      ) : null}
      {found.length > 1 ? (
        <div className="grid items-center gap-2 sm:grid-cols-[minmax(0,1fr)_17rem] sm:gap-4">
          <Checkbox
            checked={on === 0 ? false : on === found.length ? true : 'indeterminate'}
            onCheckedChange={(checked) =>
              onChoose(
                Object.fromEntries(
                  found.map((place) => [place.id, checked === true ? pick(place) : null]),
                ),
              )
            }
            label={
              <span className="text-sm">
                {t(words || show !== 'all' ? 'review.places.allFound' : 'review.places.all', {
                  count: found.length,
                })}
              </span>
            }
          />
          {levelled.length > 1 ? (
            <Select
              aria-label={t('review.places.levelAll', { count: levelled.length })}
              value={same ? levelled[0]!.choice!.level_rank : ''}
              onChange={(event) => {
                const level_rank = Number(event.target.value)
                onChoose(
                  Object.fromEntries(
                    levelled.map((place) => [place.id, { ...place.choice!, level_rank }]),
                  ),
                )
              }}
            >
              {same ? null : (
                <option value="" disabled>
                  {t('review.places.levels')}
                </option>
              )}
              {allowed.map((level) => (
                <option key={level.id} value={level.rank}>
                  {t('review.places.allAt', { level: levelName(level, tCommon) })}
                </option>
              ))}
            </Select>
          ) : null}
        </div>
      ) : null}
      {found.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {found.slice(0, limit).map((place) => (
            <PlaceRow
              key={place.id}
              product={product}
              place={place}
              levels={allowed}
              onChoose={(choice) => onChoose({ [place.id]: choice })}
              pick={() => pick(place)}
              onReaders={() => setReading(place)}
            />
          ))}
        </ul>
      ) : (
        <p role="status" className="text-sm text-fg-muted">
          {t('review.places.nothing')}
        </p>
      )}
      {found.length > limit ? (
        <div>
          <Button size="sm" onClick={() => setLimit(limit + PAGE)}>
            {t('review.places.more', { count: Math.min(PAGE, found.length - limit) })}
          </Button>
        </div>
      ) : null}
      {reading ? (
        <ReadersDialog importId={importId} place={reading} onClose={() => setReading(null)} />
      ) : null}
    </section>
  )
}

function PlaceRow({
  product,
  place,
  levels,
  pick,
  onChoose,
  onReaders,
}: {
  product: 'confluence' | 'jira'
  place: Shown
  levels: Level[]
  /** The choice it starts from. */
  pick: () => PlaceChoice
  onChoose: (choice: PlaceChoice | null) => void
  onReaders: () => void
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const { t: tCommon } = useTranslation()
  const { choice, earlier, readers } = place
  const number = (value: number) => formatNumber(value, i18n.language)
  const reach = place.readers_if_open ?? 0
  // Of who it would open to, those nobody said they read it there: told before they are let in.
  const everybody = [
    t('review.places.everybody', { count: reach, formatted: number(reach) }),
    place.extra_if_open
      ? t('review.places.extra', {
          count: place.extra_if_open,
          formatted: number(place.extra_if_open),
        })
      : null,
  ]
    .filter(Boolean)
    .join(' ')
  const reading = [
    choice?.open
      ? everybody
      : t('review.places.readers', {
          count: willRead(place),
          formatted: number(willRead(place)),
        }),
    readers?.below_level && !choice?.open
      ? t('review.places.below', {
          count: readers.below_level,
          formatted: number(readers.below_level),
        })
      : null,
    // They do not read all of it, so they are not among those above.
    readers?.some && !choice?.open
      ? t('review.places.some', { count: readers.some, formatted: number(readers.some) })
      : null,
    readers?.without_account
      ? t('review.places.without', {
          count: readers.without_account,
          formatted: number(readers.without_account),
        })
      : null,
  ]
  const notes = [
    place.key,
    t(`review.places.elements.${product}`, {
      count: place.elements,
      formatted: number(place.elements),
    }),
    place.restricted
      ? t('review.places.restricted', {
          count: place.restricted,
          formatted: number(place.restricted),
        })
      : null,
    place.personal ? t('review.places.personal') : null,
    place.archived ? t('review.places.archived') : null,
  ].filter(Boolean)
  return (
    <li className="grid gap-2 py-3 sm:grid-cols-[minmax(0,1fr)_17rem] sm:gap-4">
      <div className="grid min-w-0 gap-1">
        <Checkbox
          className="items-start"
          checked={Boolean(choice)}
          onCheckedChange={(checked) => onChoose(checked === true ? pick() : null)}
          label={
            <span className="grid min-w-0 gap-0.5 leading-snug">
              <span className="font-medium wrap-anywhere">{place.name || place.key}</span>
              <span className="text-sm text-fg-muted">{notes.join(' · ')}</span>
            </span>
          }
        />
        <div className="grid justify-items-start gap-1 pl-6 text-sm leading-snug text-fg-muted">
          {place.untold ? (
            <>
              <p className="text-warning-text">{t('review.places.untold')}</p>
              {choice ? (
                <Checkbox
                  className="items-start"
                  checked={choice.open === true}
                  onCheckedChange={(checked) =>
                    onChoose({ ...choice, open: checked === true ? true : null })
                  }
                  label={<span className="text-sm">{t('review.places.sayOpen')}</span>}
                />
              ) : null}
              {choice && !earlier ? (
                <p role="status" className={choice.open ? 'font-medium text-fg' : undefined}>
                  {place.counting
                    ? t('review.places.counting')
                    : choice.open
                      ? everybody
                      : t('review.places.wouldRead', { count: reach, formatted: number(reach) })}
                </p>
              ) : null}
            </>
          ) : earlier ? null : (
            <button
              type="button"
              onClick={onReaders}
              className={cn(
                'cursor-pointer rounded-xs text-left text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none',
                choice?.open && 'font-medium',
              )}
            >
              {place.counting ? t('review.places.counting') : reading.filter(Boolean).join(' ')}
            </button>
          )}
          {place.nobody && !isUntold(place) ? (
            <p className="text-warning-text">
              {t(`review.places.nobody.${product}`, {
                count: place.nobody,
                formatted: number(place.nobody),
              })}
            </p>
          ) : null}
          {earlier ? (
            <p>
              {t(
                earlier.trashed
                  ? 'review.places.trashed'
                  : earlier.name
                    ? 'review.places.goesOn'
                    : 'review.places.goesOnHidden',
                { name: earlier.name },
              )}
            </p>
          ) : null}
        </div>
      </div>
      {choice && !earlier ? (
        <div className="grid content-start gap-2 pl-6 sm:pl-0">
          <Select
            aria-label={t('review.places.level', { name: place.name })}
            value={choice.level_rank}
            onChange={(event) => onChoose({ ...choice, level_rank: Number(event.target.value) })}
          >
            {levels.map((level) => (
              <option key={level.id} value={level.rank}>
                {levelName(level, tCommon)}
              </option>
            ))}
          </Select>
          {place.everyone && place.readers_if_open !== null ? (
            <Select
              aria-label={t('review.places.who', { name: place.name })}
              value={choice.open ? 'open' : 'known'}
              onChange={(event) =>
                onChoose({ ...choice, open: event.target.value === 'open' ? true : null })
              }
            >
              <option value="known">{t(`review.places.whoKnown.${product}`)}</option>
              <option value="open">{t('review.places.whoOpen')}</option>
            </Select>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}
