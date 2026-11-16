import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

interface SpinnerProps {
  className?: string
  /** Announces the spinner to assistive technology. Leave unset inside a labelled control. */
  label?: string | boolean
}

export function Spinner({ className, label }: SpinnerProps) {
  const { t } = useTranslation()
  const name = label === true ? t('ui.loading') : label || undefined
  return (
    <span
      role={name ? 'status' : undefined}
      aria-label={name}
      aria-hidden={name ? undefined : true}
      className={cn(
        'inline-block size-3.5 shrink-0 animate-[spin_0.7s_linear_infinite] rounded-full border-[1.5px] border-current border-r-transparent',
        className,
      )}
    />
  )
}
