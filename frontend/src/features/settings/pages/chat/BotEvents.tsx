import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import {
  FORWARDED_EVENTS,
  callResumeEvents,
  callRotateEventsSecret,
  callSetEvents,
  callTestEvents,
  callTurnOffEvents,
  useBotAction,
  useBotDeliveries,
  useBotEvents,
} from '@/features/bots/api'
import type { Bot } from '@/features/bots/api'
import { botError } from '@/features/bots/errors'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Ask, touch } from '../pieces'
import { Fold } from './Fold'

const LOGGED = 12

/** Another program told of what happens in the channels of a bot, each time signed. */
export function BotEvents({ bot }: { bot: Bot }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tBots } = useTranslation('bots')
  const notify = useToast()
  const confirmed = useConfirmed()
  const events = useBotEvents(bot.id)
  const [url, setUrl] = useState('')
  const [secret, setSecret] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asking, setAsking] = useState<'change' | 'rotate' | 'off' | null>(null)
  const [log, setLog] = useState(false)
  const deliveries = useBotDeliveries(bot.id, log)
  const set = useBotAction(
    bot.id,
    (address: string) => confirmed(() => callSetEvents(bot.id, address)),
    ['events', 'deliveries'],
  )
  const rotate = useBotAction<void, Awaited<ReturnType<typeof callRotateEventsSecret>>>(
    bot.id,
    () => confirmed(() => callRotateEventsSecret(bot.id)),
    ['events'],
  )
  const turnOff = useBotAction<void, unknown>(bot.id, () => callTurnOffEvents(bot.id), [
    'events',
    'deliveries',
  ])
  const resume = useBotAction<void, unknown>(bot.id, () => callResumeEvents(bot.id), ['events'])
  const test = useBotAction<void, unknown>(bot.id, () => callTestEvents(bot.id), [
    'events',
    'deliveries',
  ])
  const address = events.data?.url ?? null
  const summary = !events.data
    ? null
    : !address
      ? t('wsChat.bots.events.off')
      : events.data.paused_at
        ? t('wsChat.bots.events.paused')
        : new URL(address).host

  function fail(problem: unknown) {
    setAsking(null)
    if (!isCancelled(problem)) setError(problem)
  }

  function save() {
    setError(null)
    set.mutate(url.trim(), {
      onSuccess: (result) => {
        setAsking(null)
        setUrl('')
        if (result.secret) setSecret(result.secret)
        notify({ title: tBots('events.saved') })
      },
      onError: fail,
    })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!url.trim()) return
    // A new address drops what waits for the old one: it says so before asking for a code.
    if (address) setAsking('change')
    else save()
  }

  const small = { size: 'sm', variant: 'ghost', className: touch } as const
  return (
    <Fold title={t('wsChat.bots.events.title')} value={summary}>
      {events.isError ? (
        <LoadError
          error={events.error}
          onRetry={() => void events.refetch()}
          className="p-0 sm:p-0"
        />
      ) : null}
      {error ? <FormAlert>{botError(error, tBots)}</FormAlert> : null}
      {secret ? (
        <div role="status" className="grid gap-1.5">
          <CopyField label={tBots('events.secretLabel')} value={secret} />
          <Help>{tBots('events.secretNote')}</Help>
        </div>
      ) : null}
      {address ? <p className="font-mono text-sm break-all">{address}</p> : null}
      {events.data?.paused_at ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-warning-text">
          <span className="min-w-0 flex-1">
            {tBots('events.paused', {
              reason: events.data.pause_reason ?? tBots('events.pausedNoReason'),
            })}
          </span>
          <Button
            size="sm"
            className={touch}
            loading={resume.isPending}
            onClick={() => resume.mutate(undefined, { onError: fail })}
          >
            {tBots('events.resume')}
          </Button>
        </div>
      ) : events.data?.failure_count && events.data.failing_since ? (
        <p className="text-sm text-warning-text">
          {tBots('events.failing', {
            count: events.data.failure_count,
            when: formatRelative(events.data.failing_since, i18n.language),
          })}
        </p>
      ) : null}
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <FormField
          label={address ? tBots('events.newAddress') : t('wsChat.bots.events.address')}
          help={tBots('events.addressHelp')}
          className="min-w-56 flex-1"
        >
          <Input
            value={url}
            placeholder="https://"
            inputMode="url"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setUrl(event.target.value)}
          />
        </FormField>
        <Button
          type="submit"
          className={`mb-5 ${touch}`}
          disabled={!url.trim()}
          loading={set.isPending && !asking}
        >
          {address ? tBots('events.change') : t('page.save')}
        </Button>
      </form>
      <Help>{t('wsChat.bots.events.help')}</Help>
      {address ? (
        <div className="-ml-2.5 flex flex-wrap gap-1">
          <Button
            {...small}
            loading={test.isPending}
            onClick={() =>
              test.mutate(undefined, {
                onSuccess: () => notify({ title: tBots('events.testSent') }),
                onError: fail,
              })
            }
          >
            {tBots('events.test')}
          </Button>
          <Button {...small} onClick={() => setAsking('rotate')}>
            {t('wsChat.bots.events.rotate')}
          </Button>
          <Button {...small} onClick={() => setLog(!log)} aria-expanded={log}>
            {tBots('events.logTitle')}
          </Button>
          <Button
            {...small}
            className={`text-danger-text ${touch}`}
            onClick={() => setAsking('off')}
          >
            {tBots('events.turnOff')}
          </Button>
        </div>
      ) : null}
      {address && log ? (
        deliveries.isPending ? (
          <ListLoading rows={2} />
        ) : deliveries.data?.length ? (
          <ul aria-label={tBots('events.logTitle')} className="divide-y divide-border text-sm">
            {deliveries.data.slice(0, LOGGED).map((delivery) => (
              <li key={delivery.id} className="flex flex-wrap items-baseline gap-x-3 py-1.5">
                <span className="font-mono text-xs">{delivery.event_type}</span>
                <span
                  className={
                    delivery.status === 'delivered' || delivery.status === 'pending'
                      ? 'text-fg-muted'
                      : 'text-warning-text'
                  }
                >
                  {tBots(`events.status.${delivery.status}`)}
                </span>
                <span className="min-w-0 text-xs wrap-anywhere text-fg-subtle">
                  {[formatRelative(delivery.created_at, i18n.language), delivery.error]
                    .filter(Boolean)
                    .join(', ')}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <Help>{tBots('events.logEmpty')}</Help>
        )
      ) : null}
      {address ? (
        <Help>
          {tBots('events.sentBody')}{' '}
          <span className="font-mono text-xs">{FORWARDED_EVENTS.join(', ')}</span>.{' '}
          {tBots('events.signed')}
        </Help>
      ) : null}
      <Ask
        open={asking !== null}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t(`wsChat.bots.events.${asking ?? 'off'}Title`)}
        confirmLabel={
          asking === 'change'
            ? tBots('events.change')
            : asking === 'rotate'
              ? t('wsChat.bots.events.rotate')
              : tBots('events.turnOff')
        }
        destructive={asking !== 'rotate'}
        pending={set.isPending || rotate.isPending || turnOff.isPending}
        onConfirm={() => {
          if (asking === 'change') return save()
          setError(null)
          if (asking === 'off')
            return turnOff.mutate(undefined, { onSuccess: () => setAsking(null), onError: fail })
          rotate.mutate(undefined, {
            onSuccess: (result) => {
              setAsking(null)
              if (result.secret) setSecret(result.secret)
            },
            onError: fail,
          })
        }}
      >
        <p>
          {asking === 'change'
            ? tBots('events.changeBody')
            : asking === 'rotate'
              ? tBots('events.rotateBody')
              : tBots('events.offBody')}
        </p>
      </Ask>
    </Fold>
  )
}
