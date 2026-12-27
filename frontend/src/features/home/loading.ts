import { useIsFetching } from '@tanstack/react-query'
import { useMe } from '@/api/hooks'

/**
 * Whether Home is on its way for the first time. What only adds a number around it waits:
 * asked at the same moment, it would delay what the person looks at.
 */
export function useHomeLoading(): boolean {
  const userId = useMe().data?.user.id
  return (
    useIsFetching({
      queryKey: ['home', userId],
      predicate: ({ state }) => state.data === undefined,
    }) > 0
  )
}
