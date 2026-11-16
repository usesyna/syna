import { TriangleAlert } from 'lucide-react'
import { createContext, useContext, useId } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { iconSm } from './icon'

interface FieldControl {
  id: string
  'aria-describedby'?: string
  'aria-invalid'?: true
}

const FormFieldContext = createContext<FieldControl | null>(null)

/** Props a control inside a FormField picks up: id, description and invalid state. */
export function useFieldControl(): FieldControl | null {
  return useContext(FormFieldContext)
}

interface FormFieldProps {
  label: ReactNode
  /** Short guidance under the control. Hidden while an error is shown. */
  help?: ReactNode
  /** What went wrong and how to fix it. Marks the control invalid. */
  error?: ReactNode
  optional?: boolean
  id?: string
  className?: string
  children: ReactNode
}

export function FormField({
  label,
  help,
  error,
  optional,
  id,
  className,
  children,
}: FormFieldProps) {
  const { t } = useTranslation()
  const generated = useId()
  const controlId = id ?? generated
  const messageId = `${controlId}-message`
  const message = error ?? help
  const control: FieldControl = {
    id: controlId,
    'aria-describedby': message ? messageId : undefined,
    'aria-invalid': error ? true : undefined,
  }
  return (
    <div className={cn('grid gap-1.5', className)}>
      <label htmlFor={controlId} className="flex items-baseline gap-2 text-sm font-semibold">
        {label}
        {optional ? <span className="font-regular text-fg-subtle">{t('ui.optional')}</span> : null}
      </label>
      <FormFieldContext.Provider value={control}>{children}</FormFieldContext.Provider>
      {error ? (
        <p
          id={messageId}
          className="flex items-start gap-1.5 text-xs leading-snug text-danger-text"
        >
          <TriangleAlert aria-hidden className={cn(iconSm, 'mt-px')} />
          {error}
        </p>
      ) : help ? (
        <p id={messageId} className="text-xs leading-snug text-fg-subtle">
          {help}
        </p>
      ) : null}
    </div>
  )
}
