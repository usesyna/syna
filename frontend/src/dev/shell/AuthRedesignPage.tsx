import { Calendar, CircleDot, Columns3, FileText, Rows3, Table2, Type, User } from 'lucide-react'
import { useState } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { StatusBadge } from '@/components/ui/Badge'
import { Callout } from '@/components/ui/Callout'
import { Checkbox } from '@/components/ui/Checkbox'
import { Citation, DotSeparator } from '@/components/ui/Citation'
import { iconSm } from '@/components/ui/icon'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import {
  CellPerson,
  CellTitle,
  Table,
  TableAddRow,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { cn } from '@/lib/cn'
import { CitationPeek } from './CitationPeek'
import { formatDate, jiraIssue, openQuestions, page, pullRequest, roadmap } from './fixture'

function Roadmap() {
  const { t, i18n } = useTranslation()
  const [view, setView] = useState<'table' | 'board' | 'calendar'>('table')
  return (
    <section aria-labelledby="roadmap-title" className="mt-12">
      <div className="mb-2 flex min-h-(--control-sm) flex-wrap items-center gap-2">
        <Table2 aria-hidden className="text-fg-subtle" />
        <h3
          id="roadmap-title"
          className="font-display text-xl leading-snug font-semibold tracking-heading"
        >
          Roadmap
        </h3>
        <span className="text-sm text-fg-subtle">
          {t('database.items', { count: roadmap.length })}
        </span>
        <SegmentedControl
          className="ml-auto"
          label={t('database.view')}
          value={view}
          onValueChange={setView}
          options={[
            {
              value: 'table',
              label: t('database.table'),
              icon: <Rows3 aria-hidden className={iconSm} />,
            },
            {
              value: 'board',
              label: t('database.board'),
              icon: <Columns3 aria-hidden className={iconSm} />,
            },
            {
              value: 'calendar',
              label: t('database.calendar'),
              icon: <Calendar aria-hidden className={iconSm} />,
            },
          ]}
        />
      </div>
      <div className="overflow-x-auto">
        <Table className="text-sm leading-normal">
          <colgroup>
            <col />
            <col className="w-33" />
            <col className="w-41" />
            <col className="w-29" />
          </colgroup>
          <TableHeader>
            <TableRow>
              <TableHead icon={<Type aria-hidden />}>{t('database.name')}</TableHead>
              <TableHead icon={<CircleDot aria-hidden />}>{t('database.status')}</TableHead>
              <TableHead icon={<User aria-hidden />}>{t('database.owner')}</TableHead>
              <TableHead icon={<Calendar aria-hidden />} sort="ascending">
                {t('database.due')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {roadmap.map((row) => (
              <TableRow key={row.id}>
                <TableCell>
                  <CellTitle icon={<FileText aria-hidden />}>{row.name}</CellTitle>
                </TableCell>
                <TableCell>
                  <StatusBadge status={row.status} />
                </TableCell>
                <TableCell>
                  <CellPerson person={row.owner} />
                </TableCell>
                <TableCell variant={row.soon ? 'soon' : 'date'}>
                  {formatDate(row.due, i18n.language)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <TableAddRow>{t('database.newItem')}</TableAddRow>
    </section>
  )
}

function OpenQuestions() {
  const [done, setDone] = useState(
    () => new Set(openQuestions.filter((item) => item.done).map((item) => item.id)),
  )
  return (
    <ul className="mt-2">
      {openQuestions.map((item) => {
        const checked = done.has(item.id)
        return (
          <li key={item.id} className="flex items-start gap-2.5 py-0.75">
            <Checkbox
              className="mt-[0.34em]"
              checked={checked}
              aria-labelledby={`${item.id}-text`}
              onCheckedChange={(value) =>
                setDone((current) => {
                  const next = new Set(current)
                  if (value === true) next.add(item.id)
                  else next.delete(item.id)
                  return next
                })
              }
            />
            <span
              id={`${item.id}-text`}
              className={cn(checked && 'text-fg-subtle line-through decoration-fg-disabled')}
            >
              {item.text}
              {item.id === 'q2' ? <RemoteCursor name="Luca" /> : null}
            </span>
            <span className="ml-auto pl-4 text-sm whitespace-nowrap text-fg-subtle">
              {item.who}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

/** Another editor's caret, labelled with their name. */
function RemoteCursor({ name }: { name: string }) {
  return (
    <span
      aria-hidden
      className="relative ml-px inline-block h-[1.2em] w-0.5 bg-identity-2 align-[-0.22em]"
    >
      <span className="absolute bottom-full left-0 rounded-t-xs rounded-br-xs bg-identity-2 px-1.25 py-0.5 text-2xs leading-none font-bold whitespace-nowrap text-on-identity">
        {name}
      </span>
    </span>
  )
}

export function AuthRedesignPage() {
  const { t, i18n } = useTranslation()
  return (
    <article className="mx-auto max-w-[calc(var(--measure)+var(--space-12)*2)] px-5 pt-8 pb-24 text-lg leading-relaxed sm:px-12 sm:pt-12">
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance sm:text-4xl">
        {page.title}
      </h1>
      <p className="mt-3 text-sm leading-normal text-fg-subtle [&_b]:font-medium [&_b]:text-fg-muted">
        <Trans
          i18nKey="page.edited"
          values={{
            time: t('page.minutesAgo', { count: page.editedMinutesAgo }),
            name: page.editedBy,
          }}
          components={{ b: <b /> }}
        />
        <DotSeparator className="mx-1.5 align-middle" />
        <Trans
          i18nKey="page.created"
          values={{ name: page.createdBy, date: formatDate(page.createdOn, i18n.language, false) }}
          components={{ b: <b /> }}
        />
      </p>

      <p className="mt-6">
        The Atlas Platform login has grown three separate code paths over two years, and enterprise
        customers keep falling into the gaps between them. This redesign replaces them with a single
        authentication service that handles local accounts and OIDC single sign-on, so every
        customer sees one login screen and one session model.
      </p>

      <h2 className="mt-10 font-display text-2xl leading-snug font-semibold tracking-heading">
        Context
      </h2>
      <CitationPeek
        memory={pullRequest}
        className="[&_p]:mt-3"
        lead={
          <>
            SSO became urgent when <Citation memory={jiraIssue} href={jiraIssue.url} /> started
            blocking two enterprise pilots in October. What remains is session handling, since the
            provider itself already lives in
          </>
        }
        after="."
      />

      <Callout tone="decision" label={t('callout.decision')} className="mt-5">
        We ship local login and OIDC together in v1.
      </Callout>

      <h2 className="mt-10 font-display text-2xl leading-snug font-semibold tracking-heading">
        Open questions
      </h2>
      <OpenQuestions />

      <Roadmap />
    </article>
  )
}
