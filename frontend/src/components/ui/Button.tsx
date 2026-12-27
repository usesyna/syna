import { cva } from 'class-variance-authority'
import type { VariantProps } from 'class-variance-authority'
import { Slot } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Spinner } from './Spinner'
import { Tooltip } from './Tooltip'

export const buttonVariants = cva(
  [
    'touch-area',
    'inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-sm border border-transparent',
    'leading-none font-semibold whitespace-nowrap select-none',
    'transition-[background-color,border-color,color,box-shadow,transform] duration-(--duration-fast) ease-out',
    'press focus-visible:outline-none focus-visible:shadow-focus',
    'disabled:cursor-not-allowed disabled:border-transparent disabled:bg-muted disabled:text-fg-disabled disabled:shadow-none',
    'aria-disabled:cursor-not-allowed aria-disabled:border-transparent aria-disabled:bg-muted aria-disabled:text-fg-disabled aria-disabled:shadow-none',
    'aria-busy:pointer-events-none',
  ],
  {
    variants: {
      variant: {
        primary:
          'bg-secondary text-on-secondary shadow-button hover:not-disabled:bg-secondary-hover',
        secondary:
          'border-border-strong bg-raised text-fg shadow-control hover:not-disabled:border-border-control hover:not-disabled:bg-subtle focus-visible:border-border-control',
        ghost:
          'text-fg-muted hover:not-disabled:bg-glass-hover hover:not-disabled:text-fg active:not-disabled:bg-glass-active data-[state=open]:bg-glass-active data-[state=open]:text-fg aria-pressed:bg-glass-accent aria-pressed:text-secondary-text disabled:bg-transparent aria-disabled:bg-transparent',
        destructive: 'bg-danger text-on-danger shadow-button hover:not-disabled:bg-danger-hover',
        accent: 'bg-accent text-on-accent shadow-button hover:not-disabled:bg-accent-hover',
      },
      size: {
        xs: 'h-(--control-xs) px-2 text-xs',
        sm: 'h-(--control-sm) px-2.5 text-sm',
        md: 'h-(--control-md) px-3 text-sm',
        lg: 'h-(--control-lg) px-4 text-md',
      },
      iconOnly: {
        true: 'px-0',
        false: '[&>svg:first-child]:-ml-0.5',
      },
    },
    compoundVariants: [
      { iconOnly: true, size: 'xs', className: 'w-(--control-xs)' },
      { iconOnly: true, size: 'sm', className: 'w-(--control-sm)' },
      { iconOnly: true, size: 'md', className: 'w-(--control-md)' },
      { iconOnly: true, size: 'lg', className: 'w-(--control-lg)' },
      // Icon buttons are quieter than text buttons: subtle until hovered.
      { iconOnly: true, variant: 'ghost', className: 'text-fg-subtle' },
    ],
    defaultVariants: { variant: 'secondary', size: 'md', iconOnly: false },
  },
)

type ButtonVariantProps = Omit<VariantProps<typeof buttonVariants>, 'iconOnly'>

export interface ButtonProps extends ComponentProps<'button'>, ButtonVariantProps {
  /** Renders the child element (for example a link) with button styling. */
  asChild?: boolean
  /** Shows a spinner and blocks clicks while an action runs. */
  loading?: boolean
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  loading = false,
  type,
  children,
  onClick,
  ...props
}: ButtonProps) {
  const Component = asChild ? Slot.Root : 'button'
  return (
    <Component
      className={cn(buttonVariants({ variant, size }), className)}
      type={asChild ? undefined : (type ?? 'button')}
      aria-busy={loading || undefined}
      onClick={loading ? undefined : onClick}
      {...props}
    >
      {loading && !asChild ? (
        <>
          <Spinner />
          {children}
        </>
      ) : (
        children
      )}
    </Component>
  )
}

export interface IconButtonProps extends Omit<ButtonProps, 'children' | 'asChild' | 'loading'> {
  /** Accessible name, also shown as the tooltip. */
  label: string
  icon: ReactNode
  /** Keyboard shortcut shown next to the tooltip label. */
  shortcut?: string
  /** Set to false where a tooltip would only repeat visible text. */
  tooltip?: boolean
}

export function IconButton({
  label,
  icon,
  shortcut,
  tooltip = true,
  variant = 'ghost',
  size = 'sm',
  className,
  ...props
}: IconButtonProps) {
  const button = (
    <button
      type="button"
      aria-label={label}
      className={cn(buttonVariants({ variant, size, iconOnly: true }), className)}
      {...props}
    >
      {icon}
    </button>
  )
  if (!tooltip) return button
  return (
    <Tooltip content={label} shortcut={shortcut}>
      {button}
    </Tooltip>
  )
}
