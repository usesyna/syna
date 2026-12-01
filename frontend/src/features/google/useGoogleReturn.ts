import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { useToast } from '@/lib/toast'
import { googleAccountKey } from './api'
import { googleErrorKey, readReturn } from './links'

/**
 * Coming back from Google: says how connecting went, once, and takes what the API added off
 * the address so a reload or a shared link does not say it again.
 */
export function useGoogleReturn(): void {
  const { t } = useTranslation('google')
  const { pathname, search, hash } = useLocation()
  const navigate = useNavigate()
  const notify = useToast()
  const queryClient = useQueryClient()
  const handled = useRef<string | null>(null)

  useEffect(() => {
    const result = readReturn(search)
    if (!result || handled.current === pathname + search) return
    handled.current = pathname + search
    void navigate({ pathname, search: result.search, hash }, { replace: true })
    if (result.connected) {
      void queryClient.invalidateQueries({ queryKey: googleAccountKey })
      notify({ title: t('connected') })
    } else if (result.error) {
      notify({
        tone: 'error',
        title: t('failed'),
        description: t(`errors.${googleErrorKey(result.error)}`),
      })
    }
  }, [pathname, search, hash, navigate, notify, queryClient, t])
}
