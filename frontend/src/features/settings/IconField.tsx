import { SmilePlus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { IconPicker } from '@/features/pages/IconPicker'

/** The emoji of a workspace or a project: a button that opens the picker, which can also clear it. */
export function IconField({
  value,
  onChange,
  help,
}: {
  value: string | null
  onChange: (icon: string | null) => void
  help: string
}) {
  const { t } = useTranslation('pages')
  return (
    <FormField label={t('icon.label')} help={help}>
      <div>
        <IconPicker value={value} onChange={onChange}>
          <Button
            type="button"
            aria-label={value ? t('icon.change') : t('icon.add')}
            className="min-w-(--control-md)"
          >
            {value ? (
              <span aria-hidden className="text-base leading-none">
                {value}
              </span>
            ) : (
              <>
                <SmilePlus aria-hidden className={iconSm} />
                {t('icon.add')}
              </>
            )}
          </Button>
        </IconPicker>
      </div>
    </FormField>
  )
}
