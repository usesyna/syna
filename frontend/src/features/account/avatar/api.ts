import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Me } from '@/api/hooks'
import { rememberPhotos } from '@/components/ui/photos'

/** Largest file the crop step opens: the photo sent is the 512 × 512 crop, far smaller. */
export const SOURCE_MAX_BYTES = 25 * 1024 * 1024
/** What the server takes, as `syna.limits` says. */
export const PHOTO_LIMITS = { bytes: 512 * 1024, pixels: 1024 } as const

/** Everything that draws the person learns the new photo at once. */
export function photoChanged(queryClient: QueryClient, userId: string, url: string | null): void {
  rememberPhotos([{ user_id: userId, avatar_url: url }])
  queryClient.setQueryData<Me | null>(queryKeys.me, (me) =>
    me && me.user.id === userId ? { ...me, user: { ...me.user, avatar_url: url } } : me,
  )
  // The lists that say who has which photo load again in the background.
  void queryClient.invalidateQueries({ queryKey: ['messaging', 'people'] })
  void queryClient.invalidateQueries({ queryKey: ['guests', 'contacts'] })
}

export function useSetPhoto(userId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (image: Blob) =>
      unwrap(
        api.PUT('/api/v1/auth/me/avatar', {
          body: { image: '' },
          bodySerializer: () => {
            const form = new FormData()
            form.set('image', image, image.type === 'image/webp' ? 'photo.webp' : 'photo.jpg')
            return form
          },
        }),
      ),
    onSuccess: (saved) => photoChanged(queryClient, userId, saved.avatar_url ?? null),
  })
}

export function useRemovePhoto(userId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/auth/me/avatar')),
    onSuccess: () => photoChanged(queryClient, userId, null),
  })
}
