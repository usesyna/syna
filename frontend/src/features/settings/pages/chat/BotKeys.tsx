import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import {
  callCreateToken,
  callRevokeToken,
  callRotateToken,
  useBotAction,
  useBotTokens,
} from '@/features/bots/api'
import type { Bot, BotToken } from '@/features/bots/api'
import { botError } from '@/features/bots/errors'
import { formatDate, formatRelative } from '@/lib/format'
import { Help } from '../../lines/controls'
import { Ask, Item, Items, touch } from '../pieces'
import { Fold } from './Fold'

/** The keys of a bot: each with its name, its last use and its end. A key is seen once. */
export function BotKeys({ bot }: { bot: Bot }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tBots } = useTranslation('bots')
  const confirmed = useConfirmed()
  const keys = useBotTokens(bot.id)
  const [fresh, setFresh] = useState<{ name: string; value: string; again: boolean } | null>(null)
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [ends, setEnds] = useState('')
  const [asking, setAsking] = useState<{ key: BotToken; what: 'again' | 'remove' } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const create = useBotAction(
    bot.id,
    (body: { name: string; expires_at: string | null }) =>
      confirmed(() => callCreateToken(bot.id, body)),
    ['tokens'],
  )
  const rotate = useBotAction(
    bot.id,
    (id: string) => confirmed(() => callRotateToken(bot.id, id)),
    ['tokens'],
  )
  const revoke = useBotAction(bot.id, (id: string) => callRevokeToken(bot.id, id), ['tokens'])
  const used = (key: BotToken) =>
    key.last_used_at
      ? t('wsChat.bots.keys.used', { when: formatRelative(key.last_used_at, i18n.language) })
      : t('wsChat.bots.keys.neverUsed')
  const list = keys.data
  const summary = !list
    ? null
    : !list.length
      ? t('wsChat.bots.keys.none')
      : list.length === 1
        ? t('wsChat.bots.keys.one', { used: used(list[0]!) })
        : t('wsChat.bots.keys.many', { count: list.length })

  function fail(problem: unknown) {
    setAsking(null)
    if (!isCancelled(problem)) setError(problem)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    setError(null)
    create.mutate(
      { name: name.trim(), expires_at: ends ? new Date(`${ends}T23:59:59`).toISOString() : null },
      {
        onSuccess: (key) => {
          setFresh({ name: key.name, value: key.token, again: false })
          setAdding(false)
          setName('')
          setEnds('')
        },
        onError: fail,
      },
    )
  }

  return (
    <Fold title={t('wsChat.bots.keys.title')} value={summary}>
      {error ? <FormAlert>{botError(error, tBots)}</FormAlert> : null}
      {keys.isError ? (
        <LoadError error={keys.error} onRetry={() => void keys.refetch()} className="p-0 sm:p-0" />
      ) : null}
      {fresh ? (
        <div role="status" className="grid gap-1.5">
          <CopyField label={t('wsChat.bots.keys.of', { name: fresh.name })} value={fresh.value} />
          <Help>{t(fresh.again ? 'wsChat.bots.keys.onceAgain' : 'wsChat.bots.keys.once')}</Help>
        </div>
      ) : null}
      {list?.length ? (
        <Items label={t('wsChat.bots.keys.title')}>
          {list.map((key) => (
            <Item
              key={key.id}
              title={key.name}
              sub={
                <span className="inline-block first-letter:uppercase">
                  {used(key)},{' '}
                  {key.expires_at
                    ? t('wsChat.bots.keys.ends', {
                        when: formatDate(key.expires_at, i18n.language),
                      })
                    : t('wsChat.bots.keys.endless')}
                </span>
              }
              end={
                <>
                  <Button
                    size="sm"
                    variant="ghost"
                    className={touch}
                    disabled={!bot.active}
                    onClick={() => setAsking({ key, what: 'again' })}
                  >
                    {t('wsChat.bots.keys.again')}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className={`text-danger-text ${touch}`}
                    onClick={() => setAsking({ key, what: 'remove' })}
                  >
                    {t('wsChat.bots.keys.remove')}
                  </Button>
                </>
              }
            />
          ))}
        </Items>
      ) : null}
      {adding ? (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <FormField label={t('wsChat.bots.keys.name')} className="min-w-40 flex-1">
            <Input
              autoFocus
              value={name}
              placeholder={tBots('tokens.namePlaceholder')}
              onChange={(event) => setName(event.target.value)}
            />
          </FormField>
          <FormField label={t('wsChat.bots.keys.until')} optional>
            <Input type="date" value={ends} onChange={(event) => setEnds(event.target.value)} />
          </FormField>
          <Button
            type="submit"
            className={touch}
            disabled={!name.trim()}
            loading={create.isPending}
          >
            {t('wsChat.bots.keys.make')}
          </Button>
        </form>
      ) : bot.active ? (
        <Button
          size="sm"
          className={`justify-self-start ${touch}`}
          onClick={() => {
            setFresh(null)
            setAdding(true)
          }}
        >
          {t(list?.length ? 'wsChat.bots.keys.another' : 'wsChat.bots.keys.make')}
        </Button>
      ) : (
        <Help>{t('wsChat.bots.keys.off')}</Help>
      )}
      <Ask
        open={asking !== null}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t(`wsChat.bots.keys.${asking?.what ?? 'again'}Title`, { name: asking?.key.name })}
        confirmLabel={t(`wsChat.bots.keys.${asking?.what ?? 'again'}`)}
        destructive={asking?.what === 'remove'}
        pending={rotate.isPending || revoke.isPending}
        onConfirm={() => {
          if (!asking) return
          setError(null)
          if (asking.what === 'remove')
            return revoke.mutate(asking.key.id, {
              onSuccess: () => setAsking(null),
              onError: fail,
            })
          rotate.mutate(asking.key.id, {
            onSuccess: (key) => {
              setAsking(null)
              setAdding(false)
              setFresh({ name: key.name, value: key.token, again: true })
            },
            onError: fail,
          })
        }}
      >
        <p>{t(`wsChat.bots.keys.${asking?.what ?? 'again'}Body`)}</p>
      </Ask>
    </Fold>
  )
}
