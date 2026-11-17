import { useTranslation } from 'react-i18next'
import type { Level } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'

interface LevelSelectProps {
  levels: Level[]
  /** The chosen rank. */
  value: number | undefined
  onChange: (rank: number) => void
  /** Levels above this are not offered: the person's own clearance. */
  clearance: number
  /** Levels below this are not offered, such as the level of a parent page. */
  min?: number
  /** The rank the project starts at; named in its option so that the safe choice is visible. */
  projectDefault?: number
  /** What to add after the name of the project's level, such as "(project default)". */
  defaultHint?: string
  help?: string
  className?: string
}

/** The confidentiality level to give something new, within what the person may choose. */
export function LevelSelect({
  levels,
  value,
  onChange,
  clearance,
  min = 0,
  projectDefault,
  defaultHint,
  help,
  className,
}: LevelSelectProps) {
  const { t } = useTranslation()
  const allowed = levels.filter((level) => level.rank <= clearance && level.rank >= min)
  return (
    <FormField label={t('levels.label')} help={help} className={className}>
      <Select value={value ?? ''} onChange={(event) => onChange(Number(event.target.value))}>
        {allowed.map((level) => (
          <option key={level.id} value={level.rank}>
            {levelName(level, t)}
            {level.rank === projectDefault && defaultHint ? ` ${defaultHint}` : ''}
          </option>
        ))}
      </Select>
    </FormField>
  )
}
