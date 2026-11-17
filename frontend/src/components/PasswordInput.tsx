import { Eye, EyeOff } from 'lucide-react'
import { useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'

/** A password field with a button that shows what was typed. */
export function PasswordInput(props: Omit<ComponentProps<'input'>, 'type'>) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  return (
    <span className="relative block">
      <Input {...props} type={visible ? 'text' : 'password'} className="pr-10" />
      <IconButton
        label={visible ? t('ui.hidePassword') : t('ui.showPassword')}
        tooltip={false}
        size="sm"
        aria-pressed={visible}
        icon={visible ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
        onClick={() => setVisible((value) => !value)}
        className="absolute top-1/2 right-0.5 -translate-y-1/2"
      />
    </span>
  )
}
