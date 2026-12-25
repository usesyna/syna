import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'

import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import {
  useCaptureAddress,
  useCaptureTokens,
  useCreateCaptureToken,
  useRenewCaptureAddress,
  useRevokeCaptureToken,
} from '@/features/capture/api'
import type { CaptureToken } from '@/features/capture/api'
import { Bookmarklet } from '@/features/capture/Bookmarklet'
import { formatDate, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Ask, Item, Items, LineFailed, touch } from '../pieces'
import { Copyable } from './Copyable'

export function BookmarkletLine() {
  const { t } = useTranslation('settings')
  return (
    <Line id="you.bookmarklet" value={t('youApps.bookmarklet.value')}>
      <div className="grid gap-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <Bookmarklet />
          <Help>{t('youApps.bookmarklet.drag')}</Help>
        </div>
        <Help>{t('youApps.bookmarklet.help')}</Help>
      </div>
    </Line>
  )
}

/** The private address: what the person forwards there lands among the things to sort out. */
export function ForwardLine() {
  const { t, i18n } = useTranslation('settings')
  const notify = useToast()
  const confirmed = useConfirmed()
  const query = useCaptureAddress()
  const renew = useRenewCaptureAddress()
  const [asking, setAsking] = useState(false)
  if (query.isError) return <LineFailed id="you.forward" query={query} />
  if (!query.data) return <Line id="you.forward" />
  const { enabled, address, last_used_at } = query.data
  if (!enabled) return <Line id="you.forward" value={t('youApps.forward.off')} fixed />
  const failure = renew.isError && !isCancelled(renew.error) ? renew.error : null

  async function make(done: 'created' | 'changed') {
    try {
      await confirmed(() => renew.mutateAsync())
    } catch {
      return // The refusal is shown where the person pressed.
    }
    notify({ title: t(`youApps.forward.${done}`) })
    setAsking(false)
  }

  return (
    <>
      <Line
        id="you.forward"
        value={address ? t('youApps.forward.value', { address }) : t('youApps.forward.none')}
      >
        {address ? (
          <div className="grid max-w-120 gap-3">
            <Copyable value={address} label={t('youApps.forward.label')} />
            <Help>
              {t('youApps.forward.help')}
              {last_used_at
                ? ` ${t('youApps.forward.last', { date: formatDate(last_used_at, i18n.language) })}`
                : ''}
            </Help>
            <Button
              size="sm"
              className={`justify-self-start ${touch}`}
              onClick={() => setAsking(true)}
            >
              {t('youApps.forward.change')}
            </Button>
          </div>
        ) : (
          <div className="grid justify-items-start gap-3">
            <Help>{t('youApps.forward.about')}</Help>
            {failure ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}
            <Button
              className={touch}
              loading={renew.isPending}
              onClick={() => void make('created')}
            >
              {t('youApps.forward.create')}
            </Button>
          </div>
        )}
      </Line>
      <Ask
        open={asking}
        onOpenChange={(open) => {
          if (open || renew.isPending) return
          renew.reset()
          setAsking(false)
        }}
        title={t('youApps.forward.changeTitle')}
        confirmLabel={t('youApps.forward.change')}
        destructive
        pending={renew.isPending}
        error={failure}
        onConfirm={() => void make('changed')}
      >
        <p>{t('youApps.forward.changeText')}</p>
      </Ask>
    </>
  )
}

/** Keys that can only add: for a shortcut of the phone or a script. */
export function CaptureKeysLine() {
  const { t, i18n } = useTranslation('settings')
  const keys = useCaptureTokens()
  const [leaving, setLeaving] = useState<CaptureToken | null>(null)
  if (keys.isError) return <LineFailed id="you.captureKeys" query={keys} />
  const list = keys.data
  return (
    <>
      <Line
        id="you.captureKeys"
        value={
          list &&
          (list.length
            ? joinNames(
                list.map((key) => key.name),
                i18n.language,
              )
            : t('youApps.captureKeys.none'))
        }
      >
        {list ? (
          <div className="grid gap-3">
            {list.length ? (
              <Items>
                {list.map((key) => (
                  <Item
                    key={key.id}
                    title={key.name}
                    sub={
                      key.last_used_at
                        ? t('youApps.captureKeys.used', {
                            when: formatRelative(key.last_used_at, i18n.language),
                          })
                        : t('youApps.captureKeys.neverUsed')
                    }
                    end={
                      <Button
                        size="sm"
                        variant="ghost"
                        className={touch}
                        aria-label={t('youApps.captureKeys.offNamed', { name: key.name })}
                        onClick={() => setLeaving(key)}
                      >
                        {t('youApps.captureKeys.off')}
                      </Button>
                    }
                  />
                ))}
              </Items>
            ) : null}
            <NewCaptureKey />
            <Help>{t('youApps.captureKeys.help')}</Help>
          </div>
        ) : null}
      </Line>
      {leaving ? <TurnOff token={leaving} onClose={() => setLeaving(null)} /> : null}
    </>
  )
}

function NewCaptureKey() {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const create = useCreateCaptureToken()
  const [name, setName] = useState<string | null>(null)
  if (create.data)
    return (
      <div className="grid max-w-120 gap-2">
        <p className="font-semibold">{t('youApps.key.ready', { name: create.data.name })}</p>
        <Help>{t('youApps.key.copyNow')}</Help>
        <Copyable value={create.data.token} label={t('youApps.key.secret')} />
        <Help className="wrap-anywhere">{t('youApps.captureKeys.usage')}</Help>
        <Button
          size="sm"
          className={`justify-self-start ${touch}`}
          onClick={() => {
            create.reset()
            setName(null)
          }}
        >
          {t('page.done')}
        </Button>
      </div>
    )
  if (name === null)
    return (
      <Button className={`justify-self-start ${touch}`} onClick={() => setName('')}>
        <Plus aria-hidden />
        {t('youApps.captureKeys.create')}
      </Button>
    )
  async function submit(event: FormEvent) {
    event.preventDefault()
    try {
      const made = await create.mutateAsync(name?.trim() || t('youApps.captureKeys.new'))
      await navigator.clipboard.writeText(made.token)
      notify({ title: t('youApps.captureKeys.copied') })
    } catch {
      // The refusal is shown below; a browser that does not let the page copy has the button.
    }
  }
  return (
    <form
      noValidate
      className="grid max-w-120 gap-2"
      onSubmit={(event) => void submit(event)}
      // Escape leaves the new key, not the line.
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        setName(null)
      }}
    >
      <FormField label={t('youApps.key.name')}>
        <Input
          autoFocus
          autoComplete="off"
          maxLength={120}
          className="max-[760px]:h-11"
          placeholder={t('youApps.captureKeys.example')}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </FormField>
      {create.isError && !isCancelled(create.error) ? (
        <FormAlert>{errorMessage(create.error)}</FormAlert>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" className={touch} loading={create.isPending}>
          {t('youApps.captureKeys.create')}
        </Button>
        <Button variant="ghost" className={touch} onClick={() => setName(null)}>
          {t('page.cancel')}
        </Button>
      </div>
    </form>
  )
}

function TurnOff({ token, onClose }: { token: CaptureToken; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const revoke = useRevokeCaptureToken()
  return (
    <Ask
      open
      onOpenChange={(open) => {
        if (!open && !revoke.isPending) onClose()
      }}
      title={t('youApps.captureKeys.offTitle', { name: token.name })}
      confirmLabel={t('youApps.captureKeys.off')}
      destructive
      pending={revoke.isPending}
      error={revoke.error}
      onConfirm={() =>
        revoke.mutate(token.id, {
          onSuccess: () => {
            notify({ title: t('youApps.captureKeys.turnedOff') })
            onClose()
          },
        })
      }
    >
      <p>{t('youApps.captureKeys.offText')}</p>
    </Ask>
  )
}
