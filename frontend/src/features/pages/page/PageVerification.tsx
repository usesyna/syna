import { BadgeCheck, Clock3 } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { DotSeparator } from '@/components/ui/Citation'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { iconSm } from '@/components/ui/icon'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useSummary, useSummaryError } from '@/features/memories/summary'
import { usePageOwners, useSetPageOwner, useVerifyPage } from '../api'
import type { PageOut } from '../api'
import { VerificationMark } from '../VerificationMark'

export function PageVerification({
  page,
  userId,
  canEdit,
  closed,
  children,
}: {
  page: PageOut
  userId: string
  canEdit: boolean
  closed: boolean
  children: ReactNode
}) {
  const { t, i18n } = useTranslation('pages')
  const notify = useToast()
  const [open, setOpen] = useState(false)
  const [choosingOwner, setChoosingOwner] = useState(false)
  const verify = useVerifyPage()
  // Verifying the page as it is shown confirms it as a summary of its sources too.
  const summary = useSummary({ kind: 'page', id: page.id }, !closed).data
  const summaryError = useSummaryError()
  const changeOwner = useSetPageOwner(page.id)
  const owners = usePageOwners(page.id, choosingOwner && open && canEdit && !closed)
  const verification = page.verification
  if (!verification) return <div className="mt-3">{children}</div>

  const { state, owner_id, owner_name, verified_by_name, verified_at, expires_at } = verification
  const expires = expires_at ? formatDate(expires_at, i18n.language) : null
  const verifier = verified_by_name ?? t('verification.unknownPerson')
  const label =
    state === 'verified'
      ? expires
        ? t('verification.verifiedUntil', { name: verifier, date: expires })
        : t('verification.verifiedBy', { name: verifier })
      : state === 'expired' && expires
        ? t('verification.expiredOn', { date: expires })
        : t(`verification.state.${state}`)
  const canVerify = verification.can_verify && !closed
  const canAssign = canEdit && !closed

  // An ordinary page has no summary to confirm: its own edit, not indexed yet, would refuse it.
  const confirmsSummary =
    summary && (summary.derived_from.length > 0 || summary.needs_redo || summary.possibly_stale)

  function renew() {
    verify.mutate(
      { pageId: page.id, summaryRevision: confirmsSummary ? summary.revision : undefined },
      {
        onSuccess: (updated) => {
          setOpen(false)
          const expiry = updated.verification?.expires_at
          notify({
            title: expiry
              ? t('verification.renewedUntil', { date: formatDate(expiry, i18n.language) })
              : t('verification.renewed'),
          })
        },
        onError: (error) => {
          notify({
            tone: 'error',
            title: t('verification.failed'),
            description: summaryError(error),
          })
        },
      },
    )
  }

  return (
    <div className="mt-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
        <Popover
          open={open}
          onOpenChange={(next) => {
            setOpen(next)
            if (!next) setChoosingOwner(false)
          }}
        >
          <PopoverTrigger asChild>
            <button
              type="button"
              className="-ml-1.5 inline-flex min-h-(--control-xs) cursor-pointer items-center rounded-sm px-1.5 text-left hover:bg-muted focus-visible:shadow-focus focus-visible:outline-none"
            >
              <VerificationMark state={state}>{label}</VerificationMark>
            </button>
          </PopoverTrigger>
          <PopoverContent aria-label={t('verification.details')}>
            <h2 className="mb-3 font-semibold">
              <VerificationMark state={state}>{label}</VerificationMark>
            </h2>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-2 text-xs">
              <dt className="text-fg-subtle">{t('verification.owner')}</dt>
              <dd>{owner_name ?? t('verification.noOwner')}</dd>
              {verified_at ? (
                <>
                  <dt className="text-fg-subtle">{t('verification.verifiedOn')}</dt>
                  <dd>{formatDate(verified_at, i18n.language)}</dd>
                  <dt className="text-fg-subtle">{t('verification.expiry')}</dt>
                  <dd>{expires ?? t('verification.never')}</dd>
                </>
              ) : null}
              <dt className="text-fg-subtle">{t('verification.whenOthersEdit')}</dt>
              <dd>
                {t(verification.reset_on_edit ? 'verification.resets' : 'verification.stays')}
              </dd>
            </dl>
            <p className="mt-3 text-xs text-fg-subtle">{t('verification.ranking')}</p>
            {canVerify || canAssign ? (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                {canVerify ? (
                  <Button size="sm" loading={verify.isPending} onClick={renew}>
                    <BadgeCheck aria-hidden />
                    {t(verified_at ? 'verification.renew' : 'verification.verify')}
                  </Button>
                ) : null}
                {canAssign && !choosingOwner ? (
                  <Button size="sm" variant="ghost" onClick={() => setChoosingOwner(true)}>
                    {t(owner_id ? 'verification.changeOwner' : 'verification.assignOwner')}
                  </Button>
                ) : null}
              </div>
            ) : null}
            {canAssign && choosingOwner ? (
              <div className="mt-3">
                <FormField label={t('verification.owner')}>
                  <Select
                    aria-busy={owners.isPending || changeOwner.isPending}
                    disabled={!owners.data || changeOwner.isPending}
                    value={owner_id ?? ''}
                    onChange={(event) => {
                      changeOwner.mutate(event.target.value || null, {
                        onSuccess: () => setChoosingOwner(false),
                        onError: (error) =>
                          notify({
                            tone: 'error',
                            title: t('verification.ownerFailed'),
                            description: errorMessage(error),
                          }),
                      })
                    }}
                  >
                    <option value="">{t('verification.noOwner')}</option>
                    {owner_id && !owners.data?.some((person) => person.id === owner_id) ? (
                      <option value={owner_id}>{owner_name}</option>
                    ) : null}
                    {owners.data?.map((person) => (
                      <option key={person.id} value={person.id}>
                        {person.name}
                      </option>
                    ))}
                  </Select>
                </FormField>
                {owners.isError ? (
                  <Button size="sm" variant="ghost" onClick={() => void owners.refetch()}>
                    {t('verification.retryOwners')}
                  </Button>
                ) : null}
              </div>
            ) : null}
          </PopoverContent>
        </Popover>
        {owner_name ? (
          <>
            <DotSeparator />
            <span>
              {t('verification.ownerLine', {
                name: owner_id === userId ? t('verification.you') : owner_name,
              })}
            </span>
          </>
        ) : null}
        <DotSeparator />
        {children}
      </div>

      {state === 'expired' && owner_id === userId && expires ? (
        <div
          className="mt-3 flex items-start gap-3 rounded-lg bg-warning-soft p-3 text-sm"
          role="status"
        >
          <Clock3 aria-hidden className={`${iconSm} mt-0.5 shrink-0 text-warning-text`} />
          <div>
            <p className="font-medium text-fg">
              {t('verification.expiredNotice', { date: expires })}
            </p>
            <p className="mt-1 text-fg-muted">{t('verification.expiredAdvice')}</p>
            {canVerify ? (
              <Button size="sm" className="mt-2" loading={verify.isPending} onClick={renew}>
                <BadgeCheck aria-hidden />
                {t('verification.renew')}
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}
