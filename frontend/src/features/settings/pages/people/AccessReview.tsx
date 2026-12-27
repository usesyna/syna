import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { fileOf, useReviews, useSchedule, useStart } from '@/features/accessReview/api'
import type { Months, Reviews } from '@/features/accessReview/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate } from '@/lib/format'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, LineFailed, touch } from '../pieces'

type Review = Reviews['reviews'][number]
const EVERY = ['3', '6', '12'] as const

/** How often who has access is checked again, the last checks, and the start of one. */
export function AccessReviewLine() {
  const { t, i18n } = useTranslation('accessReview')
  const workspace = useCurrentWorkspace()
  const reviews = useReviews(workspace.id)
  const schedule = useSchedule(workspace.id)
  const start = useStart(workspace.id)
  const { save, saving } = useSaveLine('ws.accessReview')
  if (reviews.isError) return <LineFailed id="ws.accessReview" query={reviews} />

  const data = reviews.data
  const months = data?.months ?? null
  const open = data?.reviews.find((review) => !review.finished_at)
  const day = (value: string) => formatDate(value, i18n.language)
  return (
    <Line
      id="ws.accessReview"
      value={data && (months ? t('line.every', { count: months }) : t('line.off'))}
      why={
        open
          ? t('line.open', { answered: open.answered, people: open.people })
          : data?.next_on
            ? t('line.next', { date: day(`${data.next_on}T12:00:00`) })
            : undefined
      }
    >
      {data ? (
        <div className="grid gap-4">
          <Help>{t('line.help')}</Help>
          <Choices
            label={t('line.label')}
            inline
            value={months ? String(months) : 'never'}
            disabled={saving}
            options={[
              { value: 'never', label: t('line.never') },
              ...EVERY.map((value) => ({
                value,
                label: t('line.every', { count: Number(value) }),
              })),
            ]}
            onChoose={(value) =>
              void save(() => schedule(value === 'never' ? null : (Number(value) as Months)), {
                undo: () => schedule(months as Months),
                keepOpen: true,
              })
            }
          />
          <div>
            {open ? (
              <Button asChild className={touch}>
                <Link to={`/w/${workspace.slug}/access-review`}>{t('line.go')}</Link>
              </Button>
            ) : (
              <Button className={touch} loading={start.isPending} onClick={() => start.mutate()}>
                {t('line.start')}
              </Button>
            )}
          </div>
          {start.isError ? <FormAlert>{errorMessage(start.error)}</FormAlert> : null}
          {data.reviews.length ? (
            <div>
              <p className="text-sm font-semibold">{t('line.past')}</p>
              <Items label={t('line.past')}>
                {data.reviews.map((review) => (
                  <Past key={review.id} review={review} date={day(review.started_at)} />
                ))}
              </Items>
            </div>
          ) : null}
        </div>
      ) : null}
    </Line>
  )
}

function Past({ review, date }: { review: Review; date: string }) {
  const { t } = useTranslation('accessReview')
  const workspace = useCurrentWorkspace()
  const silent = review.people - review.answered - review.gone - review.trashed
  const how = review.finished_at
    ? [
        t('line.result', { people: review.answered, removed: review.removed }),
        ...(review.gone ? [t('line.gone', { count: review.gone })] : []),
        ...(review.trashed ? [t('line.trashed', { count: review.trashed })] : []),
        ...(silent ? [t('line.silent', { count: silent })] : []),
      ]
    : [
        t('line.openNow', { answered: review.answered, people: review.people }),
        ...(review.gone ? [t('line.gone', { count: review.gone })] : []),
        ...(review.with_owners ? [t('line.withOwners')] : []),
      ]
  return (
    <Item
      title={t('line.of', { date })}
      sub={how.join(', ')}
      end={
        <Button asChild size="sm" variant="ghost" className={touch}>
          <a
            href={fileOf(workspace.id, review.id)}
            download
            aria-label={t('line.downloadOf', { date })}
          >
            {t('line.download')}
          </a>
        </Button>
      }
    />
  )
}
