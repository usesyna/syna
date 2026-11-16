import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

export type Identity = 1 | 2 | 3 | 4 | 5 | 6

const identityClasses: Record<Identity, string> = {
  1: 'bg-identity-1',
  2: 'bg-identity-2',
  3: 'bg-identity-3',
  4: 'bg-identity-4',
  5: 'bg-identity-5',
  6: 'bg-identity-6',
}

const sizeClasses = {
  xs: '[--avatar-size:18px]',
  sm: '[--avatar-size:20px]',
  md: '[--avatar-size:24px]',
  lg: '[--avatar-size:32px]',
} as const

export type AvatarSize = keyof typeof sizeClasses

/** A stable identity colour for a name, used when none is stored. */
export function identityFor(name: string): Identity {
  let hash = 0
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) >>> 0
  return ((hash % 6) + 1) as Identity
}

export function initialsOf(name: string, max = 2): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  return words
    .slice(0, max)
    .map((word) => word[0]?.toUpperCase() ?? '')
    .join('')
}

const avatarBase =
  'inline-grid size-(--avatar-size) shrink-0 place-items-center text-[calc(var(--avatar-size)*0.42)] leading-none font-bold tracking-[0.01em]'

interface AvatarProps {
  name: string
  /** Defaults to the first letters of the name. */
  initials?: string
  identity?: Identity
  size?: AvatarSize
  /** Squares are projects and workspaces, never people. */
  shape?: 'circle' | 'square'
  className?: string
  /** Hide from assistive technology when the name is already written next to it. */
  decorative?: boolean
}

export function Avatar({
  name,
  initials,
  identity,
  size = 'md',
  shape = 'circle',
  className,
  decorative = false,
}: AvatarProps) {
  return (
    <span
      role={decorative ? undefined : 'img'}
      aria-label={decorative ? undefined : name}
      aria-hidden={decorative || undefined}
      title={decorative ? undefined : name}
      className={cn(
        avatarBase,
        sizeClasses[size],
        identityClasses[identity ?? identityFor(name)],
        'text-on-identity',
        shape === 'square' ? 'rounded-xs font-display' : 'rounded-full',
        className,
      )}
    >
      {initials ?? initialsOf(name, shape === 'square' ? 1 : 2)}
    </span>
  )
}

export interface Person {
  name: string
  initials?: string
  identity?: Identity
}

interface AvatarStackProps {
  people: Person[]
  /** Past this many people, the rest collapse into a count. */
  max?: number
  size?: AvatarSize
  className?: string
}

export function AvatarStack({ people, max = 4, size = 'md', className }: AvatarStackProps) {
  const { t } = useTranslation()
  const shown = people.length > max ? people.slice(0, max) : people
  const rest = people.length - shown.length
  const ring = 'shadow-[0_0_0_1.5px_var(--stack-ring,var(--color-surface))]'
  return (
    <span className={cn('inline-flex items-center', className)}>
      {shown.map((person, index) => (
        <Avatar
          key={`${person.name}-${index}`}
          {...person}
          size={size}
          className={cn(ring, index > 0 && '-ml-0.5')}
        />
      ))}
      {rest > 0 ? (
        <span
          role="img"
          aria-label={t('presence.more', { count: rest })}
          className={cn(
            avatarBase,
            sizeClasses[size],
            ring,
            '-ml-0.5 rounded-full bg-muted text-fg-muted',
          )}
        >
          +{rest}
        </span>
      ) : null}
    </span>
  )
}

interface PresenceProps {
  people: Person[]
  /** For example "2 editing". */
  label?: ReactNode
  labelClassName?: string
  className?: string
}

/** Who is on this page right now. */
export function Presence({ people, label, labelClassName, className }: PresenceProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-2 text-xs whitespace-nowrap text-fg-subtle',
        className,
      )}
    >
      <AvatarStack people={people} />
      {label ? <span className={labelClassName}>{label}</span> : null}
    </span>
  )
}
