import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LockKeyhole } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap, type Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import type { PageOut } from '../api'

type Mode = Schemas['PagePrivacyChange']['mode']

export function usePrivacy(pageId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['pages', 'privacy', pageId],
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/privacy', { params: { path: { page_id: pageId } } })),
    enabled,
  })
}

export function PagePrivacy({
  page,
  userId,
  close,
}: {
  page: PageOut
  userId: string
  close: () => void
}) {
  const { t } = useTranslation('pages')
  const queryClient = useQueryClient()
  const details = usePrivacy(page.id, true)
  const [mode, setMode] = useState<Mode>(page.private ? 'members' : 'author')
  const [chosen, setChosen] = useState<string[] | null>(null)
  const [preview, setPreview] = useState<Schemas['PagePrivacyPreview'] | null>(null)
  const people = details.data?.people ?? []
  const selected = chosen ?? people.filter((p) => p.reader).map((p) => p.user_id)
  const owner = details.data?.owner_id
  const change = useMutation({
    mutationFn: (confirm: boolean) =>
      unwrap(
        api.PUT('/api/v1/pages/{page_id}/privacy', {
          params: { path: { page_id: page.id } },
          body: {
            mode,
            member_ids: mode === 'members' ? selected : [],
            confirm,
            preview_token: confirm ? preview?.preview_token : null,
          },
        }),
      ),
    onError() {
      setPreview(null)
    },
    onSuccess(result, confirm) {
      if (!confirm) {
        setPreview(result)
        return
      }
      close()
      void queryClient.invalidateQueries()
    },
  })
  const canManage = page.private
    ? owner === userId
    : page.created_by_id === userId || ['admin', 'owner'].includes(page.role)
  const author = people.find((p) => p.user_id === page.created_by_id)
  const readOnly = !canManage || page.role === 'viewer'
  // Names of the product it was brought in from: who it was kept for there.
  const there = [...(details.data?.origin?.people ?? []), ...(details.data?.origin?.groups ?? [])]
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent>
        <DialogHeader title={t(page.private ? 'privacy.share' : 'privacy.make')} />
        <DialogBody className="max-h-[60dvh] space-y-3 overflow-y-auto">
          {details.isError || change.isError ? (
            <p role="alert">{errorMessage(details.error ?? change.error)}</p>
          ) : null}
          {there.length && !preview ? (
            <p className="text-sm text-fg-muted">
              {t('privacy.source', { names: there.join(', ') })}
            </p>
          ) : null}
          {preview ? (
            <>
              <p>
                {t('privacy.gained')}{' '}
                {preview.gained.map((p) => p.name).join(', ') || t('privacy.nobody')}
              </p>
              <p>
                {t('privacy.lost')}{' '}
                {preview.lost.map((p) => p.name).join(', ') || t('privacy.nobody')}
              </p>
              {preview.hidden_people ? (
                <p>{t('privacy.hidden', { count: preview.hidden_people })}</p>
              ) : null}
              {preview.unshared?.length ? (
                <p>
                  {t('privacy.unshared', {
                    names: preview.unshared.map((p) => p.name).join(', '),
                  })}
                </p>
              ) : null}
            </>
          ) : readOnly ? (
            people.filter((p) => p.reader).map((p) => <p key={p.user_id}>{p.name}</p>)
          ) : (
            <>
              {page.private ? (
                <label className="flex flex-col gap-1">
                  {t('privacy.visibility')}
                  <select
                    className="rounded-sm border border-border bg-surface p-2"
                    value={mode}
                    onChange={(e) => setMode(e.target.value as Mode)}
                  >
                    <option value="members">{t('privacy.people')}</option>
                    <option value="project">{t('privacy.publish')}</option>
                  </select>
                </label>
              ) : page.created_by_id !== userId ? (
                <fieldset className="space-y-2">
                  <legend>{t('privacy.visibility')}</legend>
                  {(['author', 'self'] as const).map((value) => (
                    <label key={value} className="flex items-center gap-2">
                      <input
                        type="radio"
                        name="owner"
                        checked={mode === value}
                        onChange={() => setMode(value)}
                      />
                      {value === 'author'
                        ? t('privacy.author', { name: author?.name ?? t('privacy.original') })
                        : t('privacy.self')}
                    </label>
                  ))}
                </fieldset>
              ) : null}
              {mode === 'members'
                ? people.map((p) => (
                    <label key={p.user_id} className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={selected.includes(p.user_id)}
                        disabled={p.user_id === owner || !p.eligible}
                        onChange={(e) =>
                          setChosen(
                            e.target.checked
                              ? [...selected, p.user_id]
                              : selected.filter((id) => id !== p.user_id),
                          )
                        }
                      />
                      <span>{p.name}</span>
                      {!p.eligible ? <small>{t('privacy.clearance')}</small> : null}
                    </label>
                  ))
                : null}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" onClick={preview ? () => setPreview(null) : close}>
            {t(preview ? 'privacy.back' : 'privacy.close')}
          </Button>
          {readOnly ? null : (
            <Button
              disabled={!details.data || change.isPending}
              onClick={() => change.mutate(Boolean(preview))}
            >
              {t(preview ? 'privacy.confirm' : 'privacy.preview')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function PrivateStrip({
  pageId,
  userId,
  open,
}: {
  pageId: string
  userId: string
  open: () => void
}) {
  const { t } = useTranslation('pages')
  const details = usePrivacy(pageId, true)
  const others = details.data?.people.filter((p) => p.reader && p.user_id !== userId)
  const names = others?.map((person) => person.name).join(', ')
  const audience = others
    ? others.length
      ? t('privacy.chipShared', { names })
      : t('privacy.chipOnly')
    : t('privacy.private')
  return (
    <>
      <TopBarSlot slot="level">
        <span
          className="inline-flex min-w-0 items-center gap-1 rounded-full bg-subtle px-2 py-1 text-xs text-fg-muted"
          title={audience}
        >
          <LockKeyhole aria-hidden className="size-3 shrink-0" />
          <span className="truncate">{audience}</span>
        </span>
      </TopBarSlot>
      <div className="mb-4 flex items-center gap-2 rounded-sm bg-subtle px-3 py-2 text-sm text-fg-muted">
        <LockKeyhole aria-hidden className="size-4 shrink-0" />
        <span>
          {others
            ? others.length
              ? t('privacy.visible', { names })
              : t('privacy.only')
            : t('privacy.private')}
        </span>
        <Button size="xs" variant="ghost" onClick={open}>
          {t('privacy.share')}
        </Button>
      </div>
    </>
  )
}
