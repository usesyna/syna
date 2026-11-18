import { Globe, Lock } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Level } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { FormField } from '@/components/ui/FormField'
import { SearchField, Select } from '@/components/ui/Input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { accessOfPerson, audienceOfProject, isActive, roleIn } from './access'
import { useAccess } from './api'
import type { AccessMember, AccessOverview, AccessProject } from './api'
import { SettingsPage } from './SettingsPage'

type View = 'person' | 'project' | 'grid'

export function AccessPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const access = useAccess(workspace.id)
  const levels = useLevels(workspace.id)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [view, setView] = useState<View>('person')
  // The grid needs width; on a phone the two questions answer the same.
  const shown = narrow && view === 'grid' ? 'person' : view

  return (
    <SettingsPage title={t('access.title')} lead={t('access.lead')}>
      {access.isPending || levels.isPending ? (
        <ListLoading rows={5} />
      ) : access.isError ? (
        <LoadError error={access.error} onRetry={access.refetch} className="p-0 sm:p-0" />
      ) : levels.isError ? (
        <LoadError error={levels.error} onRetry={levels.refetch} className="p-0 sm:p-0" />
      ) : (
        <Tabs value={shown} onValueChange={(value) => setView(value as View)}>
          <TabsList>
            <TabsTrigger value="person">{t('access.byPerson')}</TabsTrigger>
            <TabsTrigger value="project">{t('access.byProject')}</TabsTrigger>
            {narrow ? null : <TabsTrigger value="grid">{t('access.grid')}</TabsTrigger>}
          </TabsList>
          <TabsContent value="person" className="pt-6">
            <ByPerson overview={access.data} levels={levels.data} />
          </TabsContent>
          <TabsContent value="project" className="pt-6">
            <ByProject overview={access.data} levels={levels.data} />
          </TabsContent>
          {narrow ? null : (
            <TabsContent value="grid" className="pt-6">
              <Grid overview={access.data} levels={levels.data} />
            </TabsContent>
          )}
        </Tabs>
      )}
    </SettingsPage>
  )
}

/** The level a clearance reaches: everything for owners, otherwise the highest level within it. */
function Clearance({ member, levels }: { member: AccessMember; levels: Level[] }) {
  const { t } = useTranslation('settings')
  if (member.role === 'owner') return <span className="font-medium">{t('access.everything')}</span>
  const level = [...levels].reverse().find((item) => item.rank <= member.clearance_rank)
  return level ? <LevelTag level={level} /> : <span>{t('access.nothing')}</span>
}

function VisibilityIcon({ project }: { project: AccessProject }) {
  const { t } = useTranslation('settings')
  return project.visibility === 'private' ? (
    <Lock aria-label={t('projects.private')} className="text-fg-subtle" />
  ) : (
    <Globe aria-label={t('projects.everyone')} className="text-fg-subtle" />
  )
}

function ByPerson({ overview, levels }: { overview: AccessOverview; levels: Level[] }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const [userId, setUserId] = useState(overview.members[0]?.user_id ?? '')
  const answer = accessOfPerson(overview, userId)

  return (
    <div>
      <FormField label={t('access.person')} className="max-w-90">
        <Select value={userId} onChange={(event) => setUserId(event.target.value)}>
          {overview.members.map((member) => (
            <option key={member.user_id} value={member.user_id}>
              {member.name} ({member.email})
            </option>
          ))}
        </Select>
      </FormField>
      {answer ? (
        <section aria-live="polite" aria-labelledby="person-answer" className="mt-6">
          <h3 id="person-answer" className="font-display text-lg font-semibold tracking-heading">
            {!isActive(answer.member)
              ? t('access.personInactive', { name: answer.member.name })
              : t('access.personSees', {
                  name: answer.member.name,
                  count: answer.reachable.length,
                  total: overview.projects.length,
                })}
          </h3>
          {isActive(answer.member) ? (
            <p className="mt-1 flex flex-wrap items-center gap-1.5 text-fg-muted">
              {answer.member.role === 'owner'
                ? t('access.personOwner')
                : t('access.personUpTo', { role: tCommon(`roles.${answer.member.role}`) })}
              {answer.member.role === 'owner' ? null : (
                <Clearance member={answer.member} levels={levels} />
              )}
            </p>
          ) : (
            <p className="mt-1 text-fg-muted">
              {answer.member.status === 'suspended'
                ? t('access.suspendedHelp')
                : t('access.deactivatedHelp')}
            </p>
          )}
          {answer.reachable.length > 0 ? (
            <StackedList className="mt-4">
              {answer.reachable.map(({ project, role }) => (
                <StackedItem
                  key={project.id}
                  title={
                    <span className="flex items-center gap-2">
                      <VisibilityIcon project={project} />
                      <ProjectName project={project} />
                    </span>
                  }
                  actions={<span className="text-fg-muted">{tCommon(`roles.${role}`)}</span>}
                />
              ))}
            </StackedList>
          ) : null}
          {answer.unreachable.length > 0 ? (
            <p className="mt-4 text-sm text-fg-subtle">
              <span className="font-semibold">{t('access.cannotOpen')}</span>{' '}
              {answer.unreachable.map((project) => project.name).join(', ')}
            </p>
          ) : null}
        </section>
      ) : null}
    </div>
  )
}

function ProjectName({ project }: { project: AccessProject }) {
  const workspace = useCurrentWorkspace()
  return (
    <Link
      to={paths.projectSettings(workspace.slug, project.slug)}
      className="font-medium text-fg underline-offset-2 hover:underline"
    >
      {project.name}
    </Link>
  )
}

function ByProject({ overview, levels }: { overview: AccessOverview; levels: Level[] }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [projectId, setProjectId] = useState(overview.projects[0]?.id ?? '')
  const answer = audienceOfProject(overview, projectId)
  const defaultLevel = levels.find((level) => level.rank === answer?.project.default_level_rank)

  return (
    <div>
      <FormField label={t('access.project')} className="max-w-90">
        <Select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
          {overview.projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </Select>
      </FormField>
      {answer ? (
        <section aria-live="polite" aria-labelledby="project-answer" className="mt-6">
          <h3 id="project-answer" className="font-display text-lg font-semibold tracking-heading">
            {t('access.projectSeenBy', {
              name: answer.project.name,
              count: answer.readers.length,
            })}
          </h3>
          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-fg-muted">
            {answer.project.visibility === 'private'
              ? t('access.projectPrivate')
              : t('access.projectWorkspace')}{' '}
            {defaultLevel ? (
              <>
                {t('access.projectDefault')} <LevelTag level={defaultLevel} />
              </>
            ) : null}
          </p>
          {narrow ? (
            <StackedList className="mt-4">
              {answer.readers.map(({ member, role }) => (
                <StackedItem key={member.user_id} title={<PersonName member={member} />}>
                  <StackedField label={t('access.role')}>{tCommon(`roles.${role}`)}</StackedField>
                  <StackedField label={t('access.upTo')}>
                    <Clearance member={member} levels={levels} />
                  </StackedField>
                </StackedItem>
              ))}
            </StackedList>
          ) : (
            <div className="relative mt-4 overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('access.name')}</TableHead>
                    <TableHead>{t('access.role')}</TableHead>
                    <TableHead>{t('access.upTo')}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {answer.readers.map(({ member, role }) => (
                    <TableRow key={member.user_id}>
                      <TableCell className="py-2">
                        <PersonName member={member} />
                      </TableCell>
                      <TableCell>{tCommon(`roles.${role}`)}</TableCell>
                      <TableCell>
                        <Clearance member={member} levels={levels} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          {answer.others.length > 0 ? (
            <p className="mt-4 text-sm text-fg-subtle">
              <span className="font-semibold">{t('access.cannotSee')}</span>{' '}
              {answer.others.map((member) => member.name).join(', ')}
            </p>
          ) : null}
        </section>
      ) : null}
    </div>
  )
}

function PersonName({ member }: { member: AccessMember }) {
  const { t } = useTranslation('settings')
  return (
    <span className="flex items-center gap-2.5">
      <Avatar name={member.name} userId={member.user_id} size="sm" decorative />
      <span className="font-medium text-fg">{member.name}</span>
      {member.status === 'suspended' ? <Badge tone="warning">{t('access.suspended')}</Badge> : null}
      {!member.account_active ? <Badge tone="warning">{t('access.deactivated')}</Badge> : null}
    </span>
  )
}

function Grid({ overview, levels }: { overview: AccessOverview; levels: Level[] }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const members = overview.members.filter(
    (member) =>
      !needle ||
      member.name.toLowerCase().includes(needle) ||
      member.email.toLowerCase().includes(needle),
  )
  return (
    <div>
      <p className="max-w-(--measure) text-sm text-fg-muted">{t('access.gridHelp')}</p>
      <SearchField
        value={query}
        onValueChange={setQuery}
        label={t('access.filter')}
        placeholder={t('access.filter')}
        className="mt-3 max-w-80"
      />
      <div className="relative mt-4 max-h-[70dvh] overflow-auto">
        <Table className="border-separate border-spacing-0">
          <TableHeader className="sticky top-0 z-20 bg-surface">
            <TableRow>
              <TableHead className="sticky left-0 z-30 bg-surface">{t('access.name')}</TableHead>
              <TableHead>{t('access.upTo')}</TableHead>
              {overview.projects.map((project) => (
                <TableHead key={project.id} title={project.name} className="max-w-32">
                  <VisibilityIcon project={project} />
                  <span className="max-w-24 truncate">{project.name}</span>
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {members.map((member) => (
              <TableRow key={member.user_id}>
                <TableCell className="sticky left-0 z-10 bg-surface py-2">
                  <PersonName member={member} />
                </TableCell>
                <TableCell>
                  <Clearance member={member} levels={levels} />
                </TableCell>
                {overview.projects.map((project) => {
                  const role = isActive(member) ? roleIn(member, project.id) : null
                  return (
                    <TableCell key={project.id} className={role ? 'text-fg' : 'text-fg-disabled'}>
                      {role ? (
                        tCommon(`roles.${role}`)
                      ) : (
                        <>
                          <span aria-hidden>–</span>
                          <span className="sr-only">{t('access.noAccess')}</span>
                        </>
                      )}
                    </TableCell>
                  )
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
