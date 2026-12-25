import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { RadioGroup } from 'radix-ui'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Checkbox } from '@/components/ui/Checkbox'
import { SearchField } from '@/components/ui/Input'
import { matches, searchWords } from '@/features/settings/lines/registry'
import { grantsOf, isOpen, toggled } from './reach'
import type { Reach, ReachProject } from './reach'
import { useReachWords } from './words'

/** From this many projects on, the list to choose from has a search. */
const SEARCHED = 10

/** Every open project, or only the ones chosen: the same choice for an invite and a person. */
export function ReachFields({
  label,
  voice,
  value,
  before,
  projects,
  onChange,
  disabled,
}: {
  label: string
  voice: 'will' | 'sees'
  value: Reach
  /** How it was: a project ticked again keeps the role somebody had there. */
  before: Reach
  projects: ReachProject[]
  onChange: (value: Reach) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('settings')
  const { naming } = useReachWords()
  const [query, setQuery] = useState('')
  const open = projects.filter(isOpen)
  const closed = projects.filter((project) => !isOpen(project))
  const added = new Set(grantsOf(value).map((grant) => grant.project_id))
  const words = searchWords(query)
  const hits = words.length ? projects.filter((project) => matches(words, project.name)) : projects

  const boxes = (list: ReachProject[]) => (
    <div className="grid gap-x-5 sm:grid-cols-2">
      {list.map((project) => (
        <Checkbox
          key={project.id}
          checked={added.has(project.id)}
          disabled={disabled}
          onCheckedChange={(on) => onChange(toggled(value, project.id, on === true, before))}
          className="flex min-h-8.5 min-w-0 max-[760px]:min-h-11"
          label={
            <span className="flex min-w-0 items-center gap-2">
              <ProjectMark project={project} />
              <span className="truncate" title={project.name}>
                {project.name}
              </span>
            </span>
          }
        />
      ))}
    </div>
  )

  return (
    <RadioGroup.Root
      aria-label={label}
      value={value.all ? 'all' : 'some'}
      disabled={disabled}
      onValueChange={(next) => onChange({ ...value, all: next === 'all' })}
      className="grid gap-1"
    >
      <Answer
        value="all"
        title={t(closed.length ? 'wsPeople.projects.all' : 'wsPeople.projects.allPlain')}
        hint={open.length ? t('wsPeople.projects.allHint', { names: naming(open) }) : undefined}
      />
      {value.all && closed.length ? (
        <div className="mb-1.5 pl-7">
          <p className="mb-0.5 text-sm text-fg-muted">{t('wsPeople.projects.plus')}</p>
          {boxes(closed)}
        </div>
      ) : null}
      <Answer
        value="some"
        title={t('wsPeople.projects.some')}
        hint={t(`wsPeople.projects.someHint.${voice}`)}
      />
      {value.all ? null : (
        <div className="grid gap-1 pl-7">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            {projects.length >= SEARCHED ? (
              <SearchField
                value={query}
                onValueChange={setQuery}
                label={t('wsPeople.projects.search')}
                placeholder={t('wsPeople.projects.search')}
                // Enter looks for a project, it does not send the invite around it.
                onKeyDown={(event) => event.key === 'Enter' && event.preventDefault()}
                className="min-w-40 flex-1"
              />
            ) : null}
            <span role="status" className="text-sm text-fg-muted tabular-nums">
              {t('wsPeople.projects.count', { count: added.size, total: projects.length })}
            </span>
            {added.size ? (
              <button
                type="button"
                disabled={disabled}
                onClick={() => onChange({ ...value, only: [] })}
                className="cursor-pointer rounded-xs text-sm font-semibold text-secondary-text underline-offset-3 outline-none hover:underline focus-visible:shadow-focus max-[760px]:min-h-11"
              >
                {t('wsPeople.projects.clear')}
              </button>
            ) : null}
          </div>
          {boxes(hits.filter(isOpen))}
          {hits.some((project) => !isOpen(project)) ? (
            <>
              <p className="mt-1 text-sm font-semibold">{t('wsPeople.projects.private')}</p>
              {boxes(hits.filter((project) => !isOpen(project)))}
            </>
          ) : null}
          {hits.length ? null : (
            <p className="py-1.5 text-sm text-fg-muted">{t('wsPeople.projects.noMatch')}</p>
          )}
        </div>
      )}
    </RadioGroup.Root>
  )
}

export function ProjectMark({ project }: { project: Pick<ReachProject, 'name' | 'icon'> }) {
  return <Avatar name={project.name} icon={project.icon} shape="square" size="xs" decorative />
}

function Answer({ value, title, hint }: { value: string; title: ReactNode; hint?: ReactNode }) {
  const id = useId()
  return (
    <label className="flex cursor-pointer items-start gap-2.5 py-1.5 text-md leading-snug has-disabled:cursor-default max-[760px]:min-h-11 max-[760px]:py-2.5">
      <RadioGroup.Item
        value={value}
        aria-labelledby={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className="mt-px grid size-4.5 shrink-0 cursor-pointer place-items-center rounded-full border-[1.5px] border-border-control bg-raised outline-none focus-visible:shadow-focus disabled:cursor-default data-[state=checked]:border-secondary data-[state=checked]:bg-secondary"
      >
        <RadioGroup.Indicator className="size-1.75 rounded-full bg-on-secondary" />
      </RadioGroup.Item>
      <span className="grid gap-0.5">
        <span id={id} className="font-[550]">
          {title}
        </span>
        {hint ? (
          <span id={`${id}-hint`} className="text-sm text-pretty text-fg-muted">
            {hint}
          </span>
        ) : null}
      </span>
    </label>
  )
}
