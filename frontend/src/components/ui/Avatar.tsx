import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { usePhoto } from './photos'

export type Identity = 1 | 2 | 3 | 4 | 5 | 6

const identityClasses: Record<Identity, string> = {
  1: '[--avatar-identity:var(--identity-1)] bg-(--avatar-identity)',
  2: '[--avatar-identity:var(--identity-2)] bg-(--avatar-identity)',
  3: '[--avatar-identity:var(--identity-3)] bg-(--avatar-identity)',
  4: '[--avatar-identity:var(--identity-4)] bg-(--avatar-identity)',
  5: '[--avatar-identity:var(--identity-5)] bg-(--avatar-identity)',
  6: '[--avatar-identity:var(--identity-6)] bg-(--avatar-identity)',
}

const sizeClasses = {
  xs: '[--avatar-size:18px]',
  sm: '[--avatar-size:20px]',
  md: '[--avatar-size:24px]',
  lg: '[--avatar-size:32px]',
  xl: '[--avatar-size:36px]',
} as const

export type AvatarSize = keyof typeof sizeClasses

const sizePixels: Record<AvatarSize, number> = { xs: 18, sm: 20, md: 24, lg: 32, xl: 36 }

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
  'inline-grid size-(--avatar-size) shrink-0 place-items-center text-[max(8px,calc(var(--avatar-size)*0.4))] leading-none font-bold tracking-normal shadow-[inset_0_1px_0_var(--glass-rim)]'

interface AvatarProps {
  name: string
  /** The person's account: their photo is drawn over the initials when they have one. */
  userId?: string | null
  /** A photo to draw instead of the one known for `userId`; null for initials. */
  photo?: string | null
  /** Defaults to the first letters of the name. */
  initials?: string
  identity?: Identity
  size?: AvatarSize
  /** Squares are projects and workspaces, never people. */
  shape?: 'circle' | 'square'
  /** An emoji chosen for a project or workspace: drawn in place of the initials. */
  icon?: string | null
  className?: string
  /** Hide from assistive technology when the name is already written next to it. */
  decorative?: boolean
  /** Dimmed: in presence, someone who only watches. */
  idle?: boolean
}

export function Avatar({
  name,
  userId,
  photo,
  initials,
  identity,
  size = 'md',
  shape = 'circle',
  icon,
  className,
  decorative = false,
  idle = false,
}: AvatarProps) {
  const known = usePhoto(shape === 'circle' ? userId : null)
  const wanted = photo !== undefined ? photo : known
  // Initials stay while the photo loads and when it cannot be loaded.
  const [loaded, setLoaded] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const src = wanted && wanted !== failed ? wanted : null
  const showing = src !== null && loaded === src
  if (icon && shape === 'square') {
    return (
      <span
        role={decorative ? undefined : 'img'}
        aria-label={decorative ? undefined : name}
        aria-hidden={decorative || undefined}
        title={decorative ? undefined : name}
        className={cn(
          'inline-grid size-(--avatar-size) shrink-0 place-items-center rounded-xs bg-glass-hover text-[calc(var(--avatar-size)*0.72)] leading-none',
          sizeClasses[size],
          idle && 'opacity-55 grayscale',
          className,
        )}
      >
        {icon}
      </span>
    )
  }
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
        idle
          ? 'bg-[color-mix(in_srgb,var(--avatar-identity)_45%,var(--color-muted))] text-fg-muted'
          : 'text-on-identity',
        shape === 'square' ? 'rounded-xs font-display' : 'rounded-full',
        className,
      )}
    >
      {showing ? null : (
        <span className="[grid-area:1/1]">
          {initials ?? initialsOf(name, shape === 'square' ? 1 : 2)}
        </span>
      )}
      {src ? (
        <img
          key={src}
          src={src}
          alt=""
          width={sizePixels[size]}
          height={sizePixels[size]}
          loading="lazy"
          decoding="async"
          draggable={false}
          ref={(image) => {
            // Already in the cache: no load event may come.
            if (loaded !== src && image?.complete && image.naturalWidth > 0) setLoaded(src)
          }}
          onLoad={() => setLoaded(src)}
          onError={() => setFailed(src)}
          className={cn(
            'size-full rounded-[inherit] object-cover [grid-area:1/1]',
            showing ? (idle ? 'opacity-55 grayscale' : 'opacity-100') : 'opacity-0',
          )}
        />
      ) : null}
    </span>
  )
}

export interface Person {
  name: string
  /** The person's account, for their photo. */
  userId?: string | null
  initials?: string
  identity?: Identity
  /** Only watching: drawn dimmed. */
  idle?: boolean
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
  // Each avatar is cut out of the next by a ring in the colour behind the stack.
  const ring = 'shadow-[0_0_0_2px_var(--stack-ring,var(--color-surface))]'
  return (
    <span className={cn('inline-flex items-center', className)}>
      {shown.map((person, index) => (
        <Avatar
          key={`${person.name}-${index}`}
          {...person}
          size={size}
          className={cn(ring, index > 0 && '-ml-0.75')}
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
            '-ml-0.75 rounded-full bg-muted text-fg-muted',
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
