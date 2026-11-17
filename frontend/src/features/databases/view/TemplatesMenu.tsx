import { ChevronDown, FilePlus2, LayoutTemplate, Settings2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { useDatabaseContext } from '../context'
import { TemplatesDialog } from '../templates/TemplatesDialog'

/** The other half of New: start a row from a template, or manage the templates. */
export function TemplatesMenu({
  onPick,
  quiet = false,
}: {
  onPick: (templateId: string) => void
  /** Beside a ghost New, as in a document. */
  quiet?: boolean
}) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const [managing, setManaging] = useState<'list' | 'new' | null>(null)
  const templates = database.templates
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            size="sm"
            variant={quiet ? 'ghost' : 'primary'}
            aria-label={t('templates.menu')}
            className={cn(
              'rounded-l-none px-1.5',
              quiet ? null : 'border-l border-l-on-secondary/20',
            )}
          >
            <ChevronDown aria-hidden className="size-3.5" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <DropdownMenuLabel>{t('templates.title')}</DropdownMenuLabel>
          {templates.length === 0 ? (
            <p className="px-2 pb-1.5 text-xs text-fg-subtle">{t('templates.empty')}</p>
          ) : (
            templates.map((template) => (
              <DropdownMenuItem
                key={template.id}
                icon={
                  template.icon ? (
                    <span aria-hidden>{template.icon}</span>
                  ) : (
                    <LayoutTemplate aria-hidden />
                  )
                }
                onSelect={() => onPick(template.id)}
              >
                {template.name}
              </DropdownMenuItem>
            ))
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<FilePlus2 aria-hidden />} onSelect={() => setManaging('new')}>
            {t('templates.new')}
          </DropdownMenuItem>
          {templates.length ? (
            <DropdownMenuItem icon={<Settings2 aria-hidden />} onSelect={() => setManaging('list')}>
              {t('templates.manage')}
            </DropdownMenuItem>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {managing ? (
        <TemplatesDialog startNew={managing === 'new'} onClose={() => setManaging(null)} />
      ) : null}
    </>
  )
}
