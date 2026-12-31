import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { formatDate, formatNumber } from '@/lib/format'
import { useCancel, useChoicesOnTheirWay, useChoose, useConfirm, useReadAgain } from './api'
import type { Analysis, AtlassianImport, Choices, Loss, Place, Reading } from './api'
import { Groups } from './Groups'
import { MadeAgain } from './MadeAgain'
import { headingClasses, isUntold, willRead } from './model'
import type { Shown } from './model'
import { People } from './People'
import { Places } from './Places'
import { ReadingFields } from './ReadingFields'
import { StateDot } from './StateDot'
import { StillActive } from './StillActive'
import { atlassianErrorMessage, kindName } from './words'

/** The reasons shown before the others are asked for; what is left out is always shown. */
const FIRST = 8

const chosen = (choice: NonNullable<Choices['places']>[string] | undefined) =>
  choice ? { ...choice, open: choice.open ?? null } : null

/** The places as they will be once the choices on their way are saved. */
function withChoices(places: Place[], { places: sent = {}, people_active }: Choices): Shown[] {
  // Whether people could still log in changes who reads each of them.
  const saying = people_active !== undefined && people_active !== null
  return places.map((place) => {
    if (!(place.id in sent)) return saying ? { ...place, counting: true } : place
    const choice = chosen(sent[place.id])
    // How many read it at another level, only the server knows.
    const counting = saying || (place.choice?.level_rank ?? 0) !== (choice?.level_rank ?? 0)
    return { ...place, choice, counting }
  })
}

/** Before anything is written: what comes across and what does not, then where it goes. */
export function Review({
  row,
  analysis,
  workspace,
}: {
  row: AtlassianImport
  analysis: Analysis
  workspace: Workspace
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const choose = useChoose(row.id)
  const confirm = useConfirm(row.id)
  const cancel = useCancel(row.id)
  const product = row.product ?? 'confluence'
  const sent = useChoicesOnTheirWay(row.id)
  const places = withChoices(analysis.places, sent)
  const groups = analysis.groups.map((group) =>
    sent.groups && group.name in sent.groups
      ? { ...group, group_id: sent.groups[group.name] ?? null }
      : group,
  )
  const [accepted, setAccepted] = useState(false)
  const [parity, setParity] = useState(true)
  const toAccept = analysis.to_accept
  const coming = places.filter((place) => place.choice && !isUntold(place))
  const opened = coming.filter((place) => place.choice?.open && !place.earlier).length
  // They come in, and nobody here reads them: said before it is done.
  const unread = coming.filter(
    (place) => !place.earlier && !place.counting && !willRead(place),
  ).length
  const elements = coming.reduce((sum, place) => sum + place.elements, 0)
  const problem = confirm.error ?? choose.error ?? cancel.error
  return (
    <div className="grid gap-10">
      <Facts analysis={analysis} places={places} />
      <Losses analysis={analysis} places={places} product={product} slug={workspace.slug} />
      <ReadAgain row={row} />
      {analysis.unsaid_people ? (
        <StillActive
          people={{
            ...analysis.unsaid_people,
            active: sent.people_active ?? analysis.unsaid_people.active,
          }}
          onSay={(people_active) => choose.mutate({ people_active })}
        />
      ) : null}
      <Places
        importId={row.id}
        product={product}
        places={places}
        workspace={workspace}
        onChoose={(next) => choose.mutate({ places: next })}
      />
      {groups.length ? (
        <Groups
          groups={groups}
          workspace={workspace}
          onChoose={(next) => choose.mutate({ groups: next })}
        />
      ) : null}
      {analysis.people_counts ? (
        <People
          importId={row.id}
          product={product}
          counts={analysis.people_counts}
          workspace={workspace}
          onChoose={(people) => choose.mutate({ people })}
        />
      ) : null}
      <div className="grid gap-3 border-t border-border-strong pt-5">
        {problem ? <FormAlert>{atlassianErrorMessage(problem)}</FormAlert> : null}
        <p className="max-w-(--measure) text-sm text-fg-muted">{t('review.quiet')}</p>
        {opened ? (
          <p className="max-w-(--measure) text-sm font-medium">
            {t(`review.opened.${product}`, {
              count: opened,
              formatted: formatNumber(opened, i18n.language),
            })}
          </p>
        ) : null}
        {unread ? (
          <p className="max-w-(--measure) text-sm font-medium">
            {t(`review.unread.${product}`, {
              count: unread,
              formatted: formatNumber(unread, i18n.language),
            })}
          </p>
        ) : null}
        {toAccept.length ? (
          <div className="grid max-w-(--measure) gap-2 text-sm">
            {analysis.losses
              .filter((one) => toAccept.includes(one.code))
              .map((one) => (
                <p key={one.code} className="text-warning-text">
                  {one.text}: {formatNumber(one.count, i18n.language)}.
                </p>
              ))}
            <Checkbox
              className="items-start"
              checked={accepted}
              onCheckedChange={(checked) => setAccepted(checked === true)}
              label={<span className="text-sm">{t('review.accept')}</span>}
            />
          </div>
        ) : null}
        <Checkbox
          className="items-start"
          checked={parity}
          onCheckedChange={(checked) => setParity(checked === true)}
          label={<span className="text-sm">{t('parity.choice')}</span>}
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            disabled={!coming.length || choose.isPending || (toAccept.length > 0 && !accepted)}
            loading={confirm.isPending}
            onClick={() =>
              confirm.mutate({ parity, accept: toAccept as NonNullable<Choices['accept']> })
            }
          >
            {coming.length
              ? t(`review.confirm.${product}`, {
                  count: elements,
                  formatted: formatNumber(elements, i18n.language),
                })
              : places.some((place) => place.choice)
                ? t('review.sayWho')
                : t(`review.choose.${product}`)}
          </Button>
          <Button variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            {t('review.cancel')}
          </Button>
        </div>
      </div>
    </div>
  )
}

/** In this order; what the backup does not have is not shown. */
const FACTS = [
  'space',
  'page',
  'blog',
  'project',
  'issue',
  'issue_comment',
  'comment',
  'attachment',
  'version',
  'change',
  'worklog',
  'sprint',
  'board',
]

/** What is in the backup, in figures. */
function Facts({ analysis, places }: { analysis: Analysis; places: Place[] }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const facts = FACTS.filter((kind) => analysis.counts[kind]).map(
    (kind) => [kind, analysis.counts[kind]!] as const,
  )
  const coming = places.filter((place) => place.choice && !isUntold(place)).length
  return (
    <section aria-labelledby="backup-comes" className="grid gap-3">
      <h2 id="backup-comes" className={headingClasses}>
        {t('review.facts.title')}
      </h2>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-4 border-y border-border py-4 sm:grid-cols-4">
        {facts.map(([kind, count]) => (
          <div key={kind} className="grid content-start gap-0.5">
            <dt className="text-xs font-semibold text-fg-subtle">{kindName(kind, t)}</dt>
            <dd className="font-display text-2xl leading-tight font-bold tracking-display tabular-nums">
              {formatNumber(count, i18n.language)}
            </dd>
          </div>
        ))}
      </dl>
      <p className="max-w-(--measure) text-sm text-fg-muted">
        {[
          coming < places.length
            ? t('review.facts.chosen', { count: coming, total: places.length })
            : null,
          t('review.facts.how'),
          analysis.taken_at
            ? t('review.facts.taken', { date: formatDate(analysis.taken_at, i18n.language) })
            : null,
        ]
          .filter(Boolean)
          .join(' ')}
      </p>
    </section>
  )
}

/** What does not come across as it was, by reason: what is left out before what changes form. */
function Losses({
  analysis,
  places,
  product,
  slug,
}: {
  analysis: Analysis
  places: Place[]
  product: 'confluence' | 'jira'
  slug: string
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const [all, setAll] = useState(false)
  const nobody = places.reduce(
    (sum, place) => sum + (place.choice && !isUntold(place) ? place.nobody : 0),
    0,
  )
  const untold = places.filter((place) => place.choice && isUntold(place)).length
  const unsaid = analysis.unsaid_people && !analysis.unsaid_people.active
  const own = (code: string, count: number, text: string): Loss[] =>
    count ? [{ code, state: 'missing', count, text }] : []
  const reasons: Loss[] = [
    // What is chosen and stays out for want of readers weighs more than anything else.
    ...own('place.untold', untold, t(`review.losses.${unsaid ? 'unsaid' : 'untold'}.${product}`)),
    ...own('access.nobody', nobody, t(`review.losses.nobody.${product}`)),
    ...analysis.losses.filter((one) => one.code !== 'access.nobody'),
  ]
  const missing = reasons.filter((one) => one.state === 'missing')
  const changed = reasons.filter((one) => one.state !== 'missing')
  const listed = {
    missing,
    changed: all ? changed : changed.slice(0, Math.max(0, FIRST - missing.length)),
  }
  return (
    <section aria-labelledby="backup-lost" className="grid gap-3">
      <h2 id="backup-lost" className={headingClasses}>
        {t('review.losses.title')}
      </h2>
      {analysis.looked_at ? (
        <p className="max-w-(--measure) text-sm">
          {t(`review.losses.part.${product}`, {
            converted: formatNumber(analysis.looked_at.converted, i18n.language),
            texts: formatNumber(analysis.looked_at.texts, i18n.language),
          })}
        </p>
      ) : null}
      {reasons.length ? (
        <>
          <p className="max-w-(--measure) text-sm text-fg-muted">{t('review.losses.help')}</p>
          {(['missing', 'changed'] as const).map((state) => {
            return listed[state].length ? (
              <div key={state} className="grid gap-1">
                <h3 className="flex items-center gap-2 text-sm font-semibold">
                  <StateDot state={state} />
                  {t(`review.losses.${state}`)}
                </h3>
                <ul className="divide-y divide-border border-y border-border">
                  {listed[state].map((one) => (
                    <li
                      key={one.code}
                      className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-4 py-2 text-sm"
                    >
                      <span className="wrap-anywhere">
                        {one.text}
                        <MadeAgain code={one.code} slug={slug} />
                      </span>
                      <span className="font-semibold tabular-nums">
                        {formatNumber(one.count, i18n.language)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null
          })}
          {changed.length > listed.changed.length ? (
            <div>
              <Button size="sm" onClick={() => setAll(true)}>
                {t('review.losses.all', { count: reasons.length })}
              </Button>
            </div>
          ) : null}
        </>
      ) : (
        <p className="max-w-(--measure) text-sm text-fg-muted">{t('review.losses.none')}</p>
      )}
    </section>
  )
}

/** The dates and the groups of a backup are taken as somebody says: another answer reads it
 * again, and the choices stay. */
function ReadAgain({ row }: { row: AtlassianImport }) {
  const { t } = useTranslation('atlassianImport')
  const again = useReadAgain(row.id)
  const now: Reading = {
    timezone: row.reading.timezone ?? null,
    nested_groups: row.reading.nested_groups ?? null,
  }
  const [reading, setReading] = useState(now)
  const changed = reading.timezone !== now.timezone || reading.nested_groups !== now.nested_groups
  return (
    <section aria-labelledby="backup-reading" className="grid gap-3">
      <h2 id="backup-reading" className={headingClasses}>
        {t('reading.title')}
      </h2>
      {again.error ? <FormAlert>{atlassianErrorMessage(again.error)}</FormAlert> : null}
      <ReadingFields value={reading} onChange={setReading} />
      {changed ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button loading={again.isPending} onClick={() => again.mutate(reading)}>
            {t('reading.again')}
          </Button>
          <p className="text-sm text-fg-muted">{t('reading.againHelp')}</p>
        </div>
      ) : null}
    </section>
  )
}
