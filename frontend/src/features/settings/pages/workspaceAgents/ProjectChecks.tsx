import { Checkbox } from '@/components/ui/Checkbox'

/** Some projects among many. */
export function ProjectChecks({
  label,
  projects,
  chosen,
  onChange,
}: {
  label: string
  projects: { id: string; name: string }[]
  chosen: string[]
  onChange: (ids: string[]) => void
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="grid max-h-60 w-full gap-x-4 gap-y-1 overflow-y-auto min-[561px]:grid-cols-2"
    >
      {projects.map((project) => (
        <Checkbox
          key={project.id}
          className="min-h-8 max-[760px]:min-h-11"
          label={<span className="min-w-0 wrap-anywhere">{project.name}</span>}
          checked={chosen.includes(project.id)}
          onCheckedChange={(on) =>
            onChange(
              on === true ? [...chosen, project.id] : chosen.filter((id) => id !== project.id),
            )
          }
        />
      ))}
    </div>
  )
}
