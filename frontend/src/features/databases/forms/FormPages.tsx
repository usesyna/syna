import { useQuery } from '@tanstack/react-query'
import { Link2Off } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { Skeleton } from '@/components/ui/Skeleton'
import { PublicFooter, PublicFrame } from '@/features/sharing/public/PublicFrame'
import { applyFontPair } from '@/lib/fontPair'
import { applyPalette } from '@/lib/palette'
import { readInternalForm, readPublicForm, submitInternalForm, submitPublicForm } from './api'
import { FormHeading, RespondentForm } from './RespondentForm'

function retryForm(count: number, error: unknown) {
  return count < 2 && !(isApiError(error) && error.status < 500 && error.status !== 0)
}

export function PublicFormPage() {
  const { t } = useTranslation('databases')
  const { token = '' } = useParams()
  const query = useQuery({
    queryKey: ['public-form', token],
    queryFn: () => readPublicForm(token),
    retry: retryForm,
  })
  const palette = query.data?.appearance.palette
  const fontPair = query.data?.appearance.font_pair
  const title = query.data?.title ?? t('layouts.form')
  useEffect(() => {
    if (palette) applyPalette(palette)
    if (fontPair) applyFontPair(fontPair)
  }, [palette, fontPair])
  useEffect(() => {
    document.title = title
  }, [title])
  return (
    <div className="flex min-h-dvh flex-col bg-surface text-fg">
      <meta name="robots" content="noindex, nofollow" />
      <meta name="referrer" content="no-referrer" />
      <PublicFrame>
        {query.isPending ? (
          <FormLoading />
        ) : query.isError ? (
          <FormUnavailable error={query.error} />
        ) : (
          <>
            <FormHeading data={query.data} />
            <RespondentForm
              key={token}
              data={query.data}
              submit={(values) => submitPublicForm(token, values)}
            />
          </>
        )}
      </PublicFrame>
      <PublicFooter />
    </div>
  )
}

export function InternalFormPage() {
  const { viewId = '' } = useParams()
  return (
    <div className="h-full overflow-auto pb-12">
      <PublicFrame>
        <InternalForm viewId={viewId} />
      </PublicFrame>
    </div>
  )
}

export function InternalForm({ viewId }: { viewId: string }) {
  const form = useQuery({
    queryKey: ['internal-form', viewId],
    queryFn: () => readInternalForm(viewId),
    retry: retryForm,
  })
  if (form.isPending) return <FormLoading />
  if (form.isError) return <FormUnavailable error={form.error} />
  return (
    <>
      <FormHeading data={form.data} />
      <RespondentForm
        key={viewId}
        data={form.data}
        submit={(values) => submitInternalForm(viewId, values)}
      />
    </>
  )
}

function FormLoading() {
  const { t } = useTranslation('databases')
  return (
    <div aria-busy className="grid gap-5">
      <span className="sr-only">{t('forms.loading')}</span>
      <Skeleton className="h-10 w-2/3" />
      <Skeleton className="mt-6 h-10 w-full" />
      <Skeleton className="h-10 w-full" />
    </div>
  )
}

function FormUnavailable({ error }: { error: unknown }) {
  const { t } = useTranslation('databases')
  return (
    <div className="grid max-w-110 gap-3 pt-6" role="status">
      <Link2Off aria-hidden className="size-6 text-fg-subtle" />
      <h1 className="font-display text-2xl leading-snug font-semibold tracking-heading">
        {isApiError(error, 429) ? t('forms.throttledTitle') : t('forms.unavailableTitle')}
      </h1>
      <p className="text-fg-muted">
        {isApiError(error, 429) ? t('forms.throttled') : t('forms.unavailable')}
      </p>
    </div>
  )
}
