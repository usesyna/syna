import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Token = Schemas['TokenOut']

export const tokenKeys = { all: ['tokens'] as const }

export function useTokens(options: { refetchInterval?: number } = {}) {
  return useQuery({
    queryKey: tokenKeys.all,
    queryFn: () => unwrap(api.GET('/api/v1/auth/tokens')),
    refetchInterval: options.refetchInterval,
  })
}

export const EXPIRY_CHOICES = ['30', '90', '365', 'never'] as const
export type ExpiryChoice = (typeof EXPIRY_CHOICES)[number]

/** The expiry date of a token created now, or null when it never expires. */
export function expiryFrom(choice: ExpiryChoice, now: Date = new Date()): string | null {
  if (choice === 'never') return null
  const date = new Date(now)
  date.setDate(date.getDate() + Number(choice))
  return date.toISOString()
}

export function isExpired(token: Pick<Token, 'expires_at'>, now: Date = new Date()): boolean {
  return token.expires_at !== null && new Date(token.expires_at) <= now
}
