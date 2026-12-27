import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { DialogBody, DialogClose, DialogDescription, DialogFooter } from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { fullDate } from '@/features/pages/time'
import { EXPIRY_CHOICES, expiryChoiceOf, expiryFrom } from '@/features/sharing/expiry'
import type { ExpiryChoice } from '@/features/sharing/expiry'
import { useToast } from '@/lib/toast'
import { useCandidates, usePeopleWithAccess, useShareWith } from './api'
import { KeptFor } from './KeptFor'
import { pageLink } from './paths'
import type { Candidate, GrantWrite, Person } from './api'

/** A page whose readers are shown: its kind changes a few words. */
export interface ReadPage {
  id: string
  kind: string
}

/** Who can see the page and why, and sharing it with one person at a time. */
export function PeopleWithAccess({ page, onClose }: { page: ReadPage; onClose: () => void }) {
  const { t } = useTranslation('grants')
  const list = usePeopleWithAccess(page.id)
  const mayShare = Boolean(list.data?.can_share_with_guests || list.data?.can_share_with_members)
  // What was given first: it is what the dialog is opened to look at or change.
  const people = [...(list.data?.people ?? [])].sort(
    (a, b) => Number(b.reason === 'shared') - Number(a.reason === 'shared'),
  )
  return (
    <>
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription className="sr-only">{t('people.lead')}</DialogDescription>
        {list.isError ? <FormAlert>{errorMessage(list.error)}</FormAlert> : null}
        {list.isPending ? (
          <div aria-busy className="grid gap-3">
            <span className="sr-only">{t('people.loading')}</span>
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        ) : null}
        {list.data?.can_limit ? (
          <KeptFor
            key={JSON.stringify(list.data.limited_to)}
            databaseId={page.id}
            access={list.data}
            onKept={onClose}
          />
        ) : null}
        {mayShare ? (
          <ShareWithPerson page={page} guests={list.data!.can_share_with_guests} />
        ) : null}
        {list.data ? (
          <section aria-labelledby="people-with-access">
            <h3 id="people-with-access" className="text-sm font-semibold text-fg">
              {t('people.title', { count: people.length + (list.data.hidden_people ?? 0) })}
            </h3>
            <ul className="mt-1 divide-y divide-border">
              {people.map((person) => (
                <PersonRow
                  key={person.user_id}
                  page={page}
                  person={person}
                  canRemove={list.data.can_remove}
                  canChange={
                    person.external
                      ? list.data.can_share_with_guests
                      : list.data.can_share_with_members
                  }
                />
              ))}
            </ul>
            {list.data.hidden_people ? (
              <p className="pt-2.5 text-sm text-fg-muted">
                {t('people.hidden', { count: list.data.hidden_people })}
              </p>
            ) : null}
          </section>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('close')}</Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}

/** Outside the workspace: said next to the name wherever the list shows a guest. */
export function ExternalTag() {
  const { t } = useTranslation('grants')
  return (
    <span className="shrink-0 rounded-xs bg-warning-soft px-1 py-px text-2xs leading-4 font-medium text-warning-text">
      {t('external')}
    </span>
  )
}

/** What a grant lets its person do, in a line: "Can read · Pages inside too · Until 3 January". */
export function useGrantWords() {
  const { t, i18n } = useTranslation('grants')
  return (grant: NonNullable<Person['grant']>, kind: string) =>
    [
      t(`access.${grant.access}`),
      grant.include_inside ? t(kind === 'database' ? 'insideRows' : 'inside') : null,
      grant.expires_at
        ? t(grant.expired ? 'expired' : 'until', {
            date: fullDate(grant.expires_at, i18n.language),
          })
        : null,
      grant.stopped ? t('stopped') : null,
    ]
      .filter(Boolean)
      .join(' · ')
}

function PersonRow({
  page,
  person,
  canRemove,
  canChange,
}: {
  page: ReadPage
  person: Person
  canRemove: boolean
  canChange: boolean
}) {
  const { t } = useTranslation('grants')
  const notify = useToast()
  const words = useGrantWords()
  const [editing, setEditing] = useState(false)
  const share = useShareWith(page.id)
  const { grant } = person
  const here = grant && !grant.via
  return (
    <li className="py-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <Avatar name={person.name} userId={person.user_id} decorative />
        <div className="min-w-0 flex-1 basis-48">
          <p className="flex min-w-0 items-center gap-1.5 text-sm font-medium text-fg">
            <span className="truncate">{person.name}</span>
            {person.external ? <ExternalTag /> : null}
          </p>
          <p className="text-sm text-fg-muted">
            {grant ? words(grant, page.kind) : t(`reason.${person.reason as Why}`)}
          </p>
          {here && grant.stopped ? (
            <p className="text-sm text-warning-text">{t('stoppedHelp')}</p>
          ) : null}
          {grant?.via ? (
            <p className="text-sm text-fg-subtle">
              {t('via')}{' '}
              <Link
                to={pageLink(grant.via.page_id)}
                className="text-fg-muted underline underline-offset-2 hover:text-fg"
              >
                {grant.via.title || t('untitled')}
              </Link>
            </p>
          ) : null}
        </div>
        {here && !editing ? (
          <div className="flex gap-1.5 max-sm:pl-10">
            {canChange ? (
              <Button
                size="sm"
                aria-label={t(grant.stopped ? 'confirmNamed' : 'changeNamed', {
                  name: person.name,
                })}
                onClick={() => setEditing(true)}
              >
                {t(grant.stopped ? 'confirm' : 'change')}
              </Button>
            ) : null}
            {canRemove ? (
              <Button
                size="sm"
                variant="ghost"
                className="text-danger-text"
                aria-label={t('removeNamed', { name: person.name })}
                loading={share.isPending}
                onClick={() =>
                  share.mutate(
                    { userId: person.user_id, grant: null },
                    {
                      onSuccess: () => notify({ title: t('removed', { name: person.name }) }),
                    },
                  )
                }
              >
                {t('remove')}
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {share.isError ? (
        <div className="mt-2">
          <FormAlert>{errorMessage(share.error)}</FormAlert>
        </div>
      ) : null}
      {here && editing ? (
        <div className="mt-3 sm:pl-10">
          <GrantForm
            page={page}
            userId={person.user_id}
            external={person.external}
            now={grant}
            submit={t('save')}
            onDone={() => setEditing(false)}
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : null}
    </li>
  )
}

type Why = 'workspace_admin' | 'project' | 'workspace' | 'chosen'

function ShareWithPerson({ page, guests }: { page: ReadPage; guests: boolean }) {
  const { t } = useTranslation('grants')
  const notify = useToast()
  const candidates = useCandidates(page.id, true)
  const [userId, setUserId] = useState('')
  const people = candidates.data ?? []
  const chosen = people.find((one) => one.user_id === userId)
  const database = page.kind === 'database'
  if (candidates.isError) return <FormAlert>{errorMessage(candidates.error)}</FormAlert>
  if (!candidates.data) return <Skeleton className="h-9 w-full" />
  const group = (external: boolean, label: string) => {
    const listed = people.filter((one) => one.external === external)
    return listed.length ? (
      <optgroup label={label}>
        {listed.map((one: Candidate) => (
          <option key={one.user_id} value={one.user_id} disabled={!one.cleared}>
            {one.cleared ? one.name : t('add.notCleared', { name: one.name })}
          </option>
        ))}
      </optgroup>
    ) : null
  }
  return (
    <section className="grid gap-3">
      {people.length ? (
        <FormField label={t('add.label')} help={t(database ? 'add.helpDatabase' : 'add.help')}>
          <Select value={userId} onChange={(event) => setUserId(event.target.value)}>
            <option value="">{t('add.choose')}</option>
            {group(true, t('add.guests'))}
            {group(false, t('add.members'))}
          </Select>
        </FormField>
      ) : (
        <p className="text-sm text-fg-muted">{t(guests ? 'add.noGuests' : 'add.nobody')}</p>
      )}
      {chosen ? (
        <GrantForm
          key={chosen.user_id}
          page={page}
          userId={chosen.user_id}
          external={chosen.external}
          submit={t('add.submit', { name: chosen.name })}
          onDone={() => {
            setUserId('')
            notify({ title: t('add.done', { name: chosen.name }) })
          }}
          onCancel={() => setUserId('')}
        />
      ) : null}
    </section>
  )
}

function GrantForm({
  page,
  userId,
  external,
  now,
  submit,
  onDone,
  onCancel,
}: {
  page: ReadPage
  userId: string
  external: boolean
  now?: Person['grant']
  submit: string
  onDone: () => void
  onCancel: () => void
}) {
  const { t } = useTranslation('grants')
  const { t: tSharing } = useTranslation('sharing')
  const id = useId()
  const [access, setAccess] = useState<GrantWrite['access']>(now?.access ?? 'read')
  const [inside, setInside] = useState(now?.include_inside ?? false)
  const [expiry, setExpiry] = useState<ExpiryChoice>(expiryChoiceOf(now?.expires_at ?? null))
  const [date, setDate] = useState(now?.expires_at ? localDay(new Date(now.expires_at)) : '')
  const share = useShareWith(page.id)
  const expiresAt = expiryFrom(expiry, date)
  const database = page.kind === 'database'
  return (
    <form
      className="grid gap-3 rounded-md border border-border bg-subtle p-3"
      onSubmit={(event) => {
        event.preventDefault()
        if (expiresAt === undefined) return
        share.mutate(
          { userId, grant: { access, include_inside: inside, expires_at: expiresAt } },
          { onSuccess: onDone },
        )
      }}
    >
      <div className="flex flex-wrap gap-3">
        <div className="grid min-w-40 flex-1 gap-1">
          <label htmlFor={`${id}-access`} className="text-sm font-medium text-fg">
            {t('form.access')}
          </label>
          <Select
            id={`${id}-access`}
            value={access}
            onChange={(event) => setAccess(event.target.value as GrantWrite['access'])}
          >
            <option value="read">{t('access.read')}</option>
            <option value="comment">{t('access.comment')}</option>
          </Select>
        </div>
        <div className="grid min-w-40 flex-1 gap-1">
          <label htmlFor={`${id}-expiry`} className="text-sm font-medium text-fg">
            {t('form.expiry')}
          </label>
          <Select
            id={`${id}-expiry`}
            value={expiry}
            onChange={(event) => setExpiry(event.target.value as ExpiryChoice)}
          >
            {EXPIRY_CHOICES.map((choice) => (
              <option key={choice} value={choice}>
                {choice === 'never' ? t('form.never') : tSharing(`options.expiries.${choice}`)}
              </option>
            ))}
          </Select>
          {expiry === 'date' ? (
            <Input
              type="date"
              aria-label={t('form.date')}
              min={localDay(new Date())}
              value={date}
              onChange={(event) => setDate(event.target.value)}
            />
          ) : null}
        </div>
      </div>
      <Switch
        checked={inside}
        onCheckedChange={setInside}
        className="items-start [&>button]:mt-0.5"
        label={
          <span className="grid leading-snug">
            <span className="font-medium text-fg">
              {t(database ? 'form.insideRows' : 'form.inside')}
            </span>
            <span className="text-sm text-fg-subtle">{t('form.insideHelp')}</span>
          </span>
        }
      />
      <p className="text-sm text-fg-muted">{t(external ? 'form.guestSees' : 'form.memberSees')}</p>
      {share.isError ? <FormAlert>{errorMessage(share.error)}</FormAlert> : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          size="sm"
          variant="primary"
          loading={share.isPending}
          disabled={expiresAt === undefined}
        >
          {submit}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          {t('cancel')}
        </Button>
      </div>
    </form>
  )
}

/** A day in the person's own time zone, as a date field writes it. */
function localDay(date: Date): string {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 10)
}
