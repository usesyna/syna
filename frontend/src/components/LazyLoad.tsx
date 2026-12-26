import { lazy, useEffect } from 'react'
import type { ComponentProps, ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { reloadApp } from '@/lib/frame'

const reloadKey = 'syna.chunk-reload'
const chunkError =
  /dynamically imported module|importing a module script failed|unable to preload css|loading chunk .* failed/i

function reloadOnce(error: unknown) {
  if (!(error instanceof Error) || !chunkError.test(error.message) || !navigator.onLine) return
  try {
    // Module URLs change with the build. Keep the guard across a reload of the same build.
    if (sessionStorage.getItem(reloadKey) === import.meta.url) return
    sessionStorage.setItem(reloadKey, import.meta.url)
  } catch {
    // Without a persisted guard, the reload could loop.
    return
  }
  reloadApp()
}

export function LazyLoadError({ error }: { error: unknown }) {
  const { t } = useTranslation()
  useEffect(() => reloadOnce(error), [error])
  return (
    <div role="alert" className="flex flex-wrap items-center gap-2 p-3 text-sm text-fg">
      <span>{t('load.chunk')}</span>
      <Button size="xs" onClick={reloadApp}>
        {t('load.reloadPage')}
      </Button>
    </div>
  )
}

/** A failed import renders in the same place as the component it was loading. */
// Match React.lazy's constraint so the loaded component keeps its own props.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function lazyWithRecovery<View extends ComponentType<any>>(
  load: () => Promise<{ default: View }>,
  ErrorView: ComponentType<ComponentProps<View> & { error: unknown }> = LazyLoadError,
) {
  return lazy<View>(async () => {
    try {
      return await load()
    } catch (error) {
      const Failed = (props: ComponentProps<View>) => <ErrorView {...props} error={error} />
      return { default: Failed as unknown as View }
    }
  })
}
