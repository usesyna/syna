import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'

interface KbdProps extends ComponentProps<'kbd'> {
  /** Inverse is for keys shown inside a tooltip. */
  tone?: 'default' | 'inverse'
}

export function Kbd({ className, tone = 'default', ...props }: KbdProps) {
  return (
    <kbd
      className={cn(
        'inline-flex h-4.5 min-w-4.5 items-center justify-center rounded-xs px-1 font-text text-2xs leading-none font-semibold',
        // A key means nothing on a touch screen.
        '[@media(hover:none)]:hidden',
        tone === 'inverse'
          ? 'bg-fg-inverse/16 text-fg-inverse'
          : 'bg-glass-hover text-fg-subtle shadow-[inset_0_0_0_1px_var(--glass-divider)]',
        className,
      )}
      {...props}
    />
  )
}

/** The platform modifier key: ⌘ on Apple devices, Ctrl elsewhere. */
export function modKeyLabel(): string {
  if (typeof navigator === 'undefined') return 'Ctrl '
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent) ? '⌘' : 'Ctrl '
}

/** The Alt key: ⌥ on Apple devices. */
export function altKeyLabel(): string {
  return modKeyLabel() === '⌘' ? '⌥' : 'Alt '
}
