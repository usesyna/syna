import '@/dev/i18n'
import {
  ArrowUp,
  Check,
  ChevronDown,
  Calendar,
  CircleDot,
  Columns3,
  Ellipsis,
  FileText,
  Flag,
  Hash,
  Link as LinkIcon,
  ListFilter,
  Maximize2,
  Moon,
  Plus,
  Rows3,
  Share,
  Shield,
  SquarePen,
  Star,
  Sun,
  Trash2,
  Type,
  User,
  GitFork,
} from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar, Presence } from '@/components/ui/Avatar'
import type { Identity } from '@/components/ui/Avatar'
import {
  AutoExtractedBadge,
  Badge,
  Chip,
  Count,
  LEVELS,
  LevelBadge,
  RemovableChip,
  SourceTag,
  STATUSES,
  StatusBadge,
} from '@/components/ui/Badge'
import { Button, buttonVariants, IconButton } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import {
  AssistantMessage,
  CitationRef,
  Composer,
  SourceItem,
  SourceList,
  UserMessage,
} from '@/components/ui/Chat'
import { Checkbox, Switch } from '@/components/ui/Checkbox'
import { Citation, CitationChip, CitationUnavailable, DotSeparator } from '@/components/ui/Citation'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  menuItemClasses,
  menuLabelClasses,
  menuSeparatorClasses,
  menuSurfaceClasses,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Input, SearchField, Select, Textarea } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { MarkTile } from '@/components/ui/Mark'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { SOURCE_KINDS } from '@/components/ui/sources'
import { Spinner } from '@/components/ui/Spinner'
import {
  CellEmpty,
  CellPerson,
  CellTitle,
  Table,
  TableAddRow,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { Toast, ToastProvider, ToastViewport } from '@/components/ui/Toast'
import { Tooltip } from '@/components/ui/Tooltip'
import { Sidebar } from '@/features/shell/Sidebar'
import { cn } from '@/lib/cn'
import { useTheme } from '@/lib/theme'
import type devEn from './locales/en.json'
import { CitationPeek } from './shell/CitationPeek'
import {
  conversation,
  formatDate,
  jiraIssue,
  navTargets,
  people,
  projects,
  pullRequest,
  sources,
  user,
  workspace,
} from './shell/fixture'

type RowKey = keyof typeof devEn.rows
type SectionKey = keyof typeof devEn.sections

// Forced visual states, mirroring the reference sheet's is-hover and is-focus.
const focusRing = 'outline-2 outline-offset-2 outline-focus'
const inputFocus = 'border-focus ring-3 ring-focus-soft'

const SECTIONS: SectionKey[] = [
  'foundations',
  'buttons',
  'inputs',
  'selection',
  'badges',
  'citations',
  'people',
  'overlays',
  'table',
  'feedback',
  'chat',
  'sidebar',
]

function Section({ id, children }: { id: SectionKey; children: ReactNode }) {
  const { t } = useTranslation('dev')
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="mt-16 scroll-mt-6">
      <h2
        id={`${id}-title`}
        className="pb-3 font-display text-2xl leading-snug font-semibold tracking-heading"
      >
        {t(`sections.${id}`)}
      </h2>
      {children}
    </section>
  )
}

function Row({
  name,
  wide = false,
  stack = false,
  center = false,
  children,
}: {
  name: RowKey
  wide?: boolean
  stack?: boolean
  center?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation('dev')
  return (
    <div
      className={cn(
        'grid gap-x-10 gap-y-3 border-t border-border py-5',
        wide ? 'grid-cols-1 gap-y-4' : 'grid-cols-1 md:grid-cols-[232px_minmax(0,1fr)]',
      )}
    >
      <div>
        <h3 className="text-md font-semibold">{t(`rows.${name}.name`)}</h3>
        <p className={cn('mt-1 text-sm leading-normal text-fg-muted', wide && 'max-w-[62ch]')}>
          {t(`rows.${name}.use`)}
        </p>
      </div>
      <div
        className={cn(
          'flex min-w-0 flex-wrap items-start gap-x-5 gap-y-4 self-start',
          stack && 'flex-col gap-4',
          center && 'items-center',
        )}
      >
        {children}
      </div>
    </div>
  )
}

function Demo({
  state,
  className,
  children,
}: {
  state: string
  className?: string
  children: ReactNode
}) {
  return (
    <div className={cn('grid justify-items-start gap-1.5', className)}>
      {children}
      <span className="text-xs font-medium text-fg-subtle">{state}</span>
    </div>
  )
}

function Swatch({ name, token, children }: { name: string; token: string; children: ReactNode }) {
  return (
    <div className="grid gap-1.5">
      {children}
      <span className="text-xs font-semibold">{name}</span>
      <span className="font-mono text-xs text-fg-subtle">{token}</span>
    </div>
  )
}

const chipBox =
  'grid h-11 place-items-center overflow-hidden rounded-sm border border-border-strong text-md font-semibold'

function Foundations() {
  const { t } = useTranslation('dev')
  const surfaces = [
    ['canvas', 'bg-canvas', '--color-canvas'],
    ['surface', 'bg-surface', '--color-surface'],
    ['panel', 'bg-panel', '--color-panel'],
    ['subtle', 'bg-subtle', '--color-subtle'],
    ['muted', 'bg-muted', '--color-muted'],
    ['raised', 'bg-raised', '--color-raised'],
  ] as const
  const texts = [
    ['default', 'text-fg', '--color-fg'],
    ['fgMuted', 'text-fg-muted', '--color-fg-muted'],
    ['fgSubtle', 'text-fg-subtle', '--color-fg-subtle'],
    ['fgDisabled', 'text-fg-disabled', '--color-fg-disabled'],
  ] as const
  const pairs = [
    ['pine', 'bg-secondary', 'bg-secondary-soft', '--color-secondary'],
    ['coral', 'bg-accent', 'bg-accent-soft', '--color-accent'],
    ['success', 'bg-success', 'bg-success-soft', '--color-success'],
    ['warning', 'bg-warning', 'bg-warning-soft', '--color-warning'],
    ['danger', 'bg-danger', 'bg-danger-soft', '--color-danger'],
    ['info', 'bg-info', 'bg-info-soft', '--color-info'],
  ] as const
  const grid = 'grid w-full grid-cols-[repeat(auto-fill,minmax(148px,1fr))] gap-x-3 gap-y-4'
  const shape =
    'grid h-14 w-18 place-items-center border border-border-strong bg-subtle font-mono text-xs text-fg-muted'
  const lifted =
    'grid h-14 w-28 place-items-center border border-border bg-raised font-mono text-xs text-fg-muted'
  return (
    <Section id="foundations">
      <Row name="surfaces">
        <div className={grid}>
          {surfaces.map(([key, bg, token]) => (
            <Swatch key={key} name={t(`swatches.${key}`)} token={token}>
              <span className={cn(chipBox, bg)} />
            </Swatch>
          ))}
        </div>
      </Row>
      <Row name="text">
        <div className={grid}>
          {texts.map(([key, color, token]) => (
            <Swatch key={key} name={t(`swatches.${key}`)} token={token}>
              <span className={cn(chipBox, color)}>Aa</span>
            </Swatch>
          ))}
        </div>
      </Row>
      <Row name="colors">
        <div className={grid}>
          {pairs.map(([key, strong, soft, token]) => (
            <Swatch key={key} name={t(`swatches.${key}`)} token={token}>
              <span className={cn(chipBox, 'grid-cols-2 place-items-stretch')}>
                <i className={strong} />
                <i className={soft} />
              </span>
            </Swatch>
          ))}
        </div>
      </Row>
      <Row name="type">
        <div className="grid w-full">
          {(
            [
              [
                'font-display text-4xl font-bold leading-tight tracking-display',
                'Authentication redesign',
                'display 4xl / bold',
              ],
              [
                'font-display text-2xl font-semibold leading-snug tracking-heading',
                'Open questions',
                'display 2xl / semibold',
              ],
              [
                'font-display text-xl font-semibold leading-snug tracking-heading',
                'Roadmap',
                'display xl / semibold',
              ],
              [
                'text-lg leading-relaxed',
                'Every customer sees one login screen and one session model.',
                'text lg / regular / relaxed',
              ],
              [
                'text-md',
                'The deadline moved from November 14 to November 28.',
                'text md / regular',
              ],
              ['text-sm font-medium', 'Review inbox', 'text sm / medium'],
              [
                'text-xs text-fg-subtle',
                'Edited 4 minutes ago by Marta Rossi',
                'text xs / regular',
              ],
            ] as const
          ).map(([classes, sample, spec], index) => (
            <div
              key={spec}
              className={cn(
                'grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-5 py-2',
                index > 0 && 'border-t border-dashed border-border',
              )}
            >
              <span className={classes}>{sample}</span>
              <span className="font-mono text-xs whitespace-nowrap text-fg-subtle">{spec}</span>
            </div>
          ))}
        </div>
      </Row>
      <Row name="radius" center>
        <span className={cn(shape, 'rounded-xs')}>xs 4</span>
        <span className={cn(shape, 'rounded-sm')}>sm 6</span>
        <span className={cn(shape, 'rounded-md')}>md 8</span>
        <span className={cn(shape, 'rounded-lg')}>lg 12</span>
        <span className={cn(lifted, 'ml-5 rounded-md shadow-pop')}>shadow-pop</span>
        <span className={cn(lifted, 'rounded-lg shadow-dialog')}>shadow-dialog</span>
      </Row>
    </Section>
  )
}

function Buttons() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  const filterIcon = <ListFilter aria-hidden className={iconSm} />
  return (
    <Section id="buttons">
      <Row name="primary">
        <Demo state={s('default')}>
          <Button variant="primary">{t('samples.save')}</Button>
        </Demo>
        <Demo state={s('hover')}>
          <Button variant="primary" className="bg-secondary-hover">
            {t('samples.save')}
          </Button>
        </Demo>
        <Demo state={s('focus')}>
          <Button variant="primary" className={focusRing}>
            {t('samples.save')}
          </Button>
        </Demo>
        <Demo state={s('loading')}>
          <Button variant="primary" loading>
            {t('samples.saving')}
          </Button>
        </Demo>
        <Demo state={s('disabled')}>
          <Button variant="primary" disabled>
            {t('samples.save')}
          </Button>
        </Demo>
      </Row>
      <Row name="secondary">
        <Demo state={s('default')}>
          <Button>{t('samples.cancel')}</Button>
        </Demo>
        <Demo state={s('hover')}>
          <Button className="border-fg-disabled bg-subtle">{t('samples.cancel')}</Button>
        </Demo>
        <Demo state={s('focus')}>
          <Button className={focusRing}>{t('samples.cancel')}</Button>
        </Demo>
        <Demo state={s('withIcon')}>
          <Button>
            <Maximize2 aria-hidden className={iconSm} />
            {t('samples.openBoard')}
          </Button>
        </Demo>
        <Demo state={s('disabled')}>
          <Button disabled>{t('samples.cancel')}</Button>
        </Demo>
      </Row>
      <Row name="ghost">
        <Demo state={s('default')}>
          <Button variant="ghost">
            {filterIcon}
            {t('samples.filter')}
          </Button>
        </Demo>
        <Demo state={s('hover')}>
          <Button variant="ghost" className="bg-muted text-fg">
            {filterIcon}
            {t('samples.filter')}
          </Button>
        </Demo>
        <Demo state={s('focus')}>
          <Button variant="ghost" className={focusRing}>
            {filterIcon}
            {t('samples.filter')}
          </Button>
        </Demo>
        <Demo state={s('disabled')}>
          <Button variant="ghost" disabled>
            {filterIcon}
            {t('samples.filter')}
          </Button>
        </Demo>
      </Row>
      <Row name="destructive">
        <Demo state={s('default')}>
          <Button variant="destructive">{t('samples.deletePage')}</Button>
        </Demo>
        <Demo state={s('hover')}>
          <Button variant="destructive" className="bg-danger-hover">
            {t('samples.deletePage')}
          </Button>
        </Demo>
        <Demo state={s('focus')}>
          <Button variant="destructive" className={focusRing}>
            {t('samples.deletePage')}
          </Button>
        </Demo>
        <Demo state={s('disabled')}>
          <Button variant="destructive" disabled>
            {t('samples.deletePage')}
          </Button>
        </Demo>
      </Row>
      <Row name="accent">
        <Demo state={s('default')}>
          <IconButton
            variant="accent"
            label={t('samples.askSyna')}
            icon={<ArrowUp aria-hidden />}
          />
        </Demo>
        <Demo state={s('hover')}>
          <IconButton
            variant="accent"
            label={t('samples.askSyna')}
            icon={<ArrowUp aria-hidden />}
            className="bg-accent-hover"
          />
        </Demo>
        <Demo state={s('emptyInput')}>
          <IconButton
            variant="accent"
            label={t('samples.askSyna')}
            icon={<ArrowUp aria-hidden />}
            disabled
          />
        </Demo>
        <Demo state={s('withLabel')}>
          <Button variant="accent">{t('samples.askSyna')}</Button>
        </Demo>
      </Row>
      <Row name="sizes" center>
        <Demo state={s('small')}>
          <Button variant="primary" size="sm">
            {t('samples.share')}
          </Button>
        </Demo>
        <Demo state={s('medium')}>
          <Button variant="primary">{t('samples.share')}</Button>
        </Demo>
        <Demo state={s('large')}>
          <Button variant="primary" size="lg">
            {t('samples.continueSso')}
          </Button>
        </Demo>
      </Row>
      <Row name="iconOnly" center>
        <Demo state={s('ghost')}>
          <IconButton label={t('samples.more')} icon={<Ellipsis aria-hidden />} />
        </Demo>
        <Demo state={s('hover')}>
          <IconButton
            label={t('samples.more')}
            icon={<Ellipsis aria-hidden />}
            className="bg-muted text-fg"
          />
        </Demo>
        <Demo state={s('secondary')}>
          <IconButton
            variant="secondary"
            size="md"
            label={t('samples.copyLink')}
            icon={<LinkIcon aria-hidden />}
          />
        </Demo>
        <Demo state={s('primary')}>
          <IconButton
            variant="primary"
            size="md"
            label={t('samples.newPage')}
            icon={<Plus aria-hidden />}
          />
        </Demo>
        <Demo state={s('disabled')}>
          <IconButton label={t('samples.more')} icon={<Ellipsis aria-hidden />} disabled />
        </Demo>
      </Row>
    </Section>
  )
}

function Inputs() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  const [query, setQuery] = useState('')
  const [typed, setTyped] = useState('okta redirect')
  const w = 'w-65'
  return (
    <Section id="inputs">
      <Row name="input">
        <Demo state={s('empty')} className={w}>
          <Input placeholder={t('samples.projectName')} aria-label={t('samples.projectName')} />
        </Demo>
        <Demo state={s('focus')} className={w}>
          <Input
            defaultValue="Atlas Platform"
            aria-label={t('samples.projectName')}
            className={inputFocus}
          />
        </Demo>
        <Demo state={s('filled')} className={w}>
          <Input defaultValue="Atlas Platform" aria-label={t('samples.projectName')} />
        </Demo>
        <Demo state={s('disabled')} className={w}>
          <Input defaultValue="Atlas Platform" aria-label={t('samples.projectName')} disabled />
        </Demo>
      </Row>
      <Row name="search">
        <Demo state={s('empty')} className={w}>
          <SearchField
            className="w-full"
            value={query}
            onValueChange={setQuery}
            label={t('samples.searchMemories')}
            placeholder={t('samples.searchMemories')}
            shortcut={`${modKeyLabel()}K`}
          />
        </Demo>
        <Demo state={s('typing')} className={w}>
          <SearchField
            className="w-full [&_input]:border-focus [&_input]:ring-3 [&_input]:ring-focus-soft"
            value={typed}
            onValueChange={setTyped}
            label={t('samples.searchMemories')}
            placeholder={t('samples.searchMemories')}
          />
        </Demo>
      </Row>
      <Row name="select">
        <Demo state={s('default')} className={w}>
          <Select aria-label={t('samples.role')} className="w-full">
            {(['editor', 'owner', 'admin', 'viewer'] as const).map((role) => (
              <option key={role}>{t(`samples.roles.${role}`)}</option>
            ))}
          </Select>
        </Demo>
        <Demo state={s('disabled')} className={w}>
          <Select aria-label={t('samples.role')} className="w-full" disabled>
            <option>{t('samples.roles.owner')}</option>
          </Select>
        </Demo>
      </Row>
      <Row name="field">
        <FormField label={t('samples.issuerUrl')} help={t('samples.issuerHelp')} className={w}>
          <Input type="url" defaultValue="https://acme.okta.com" />
        </FormField>
        <FormField label={t('samples.clientSecret')} error={t('samples.secretError')} className={w}>
          <Input defaultValue="sk_live_4f" />
        </FormField>
        <FormField label={t('samples.reviewNote')} optional className={w}>
          <Textarea rows={3} placeholder={t('samples.reviewNotePlaceholder')} />
        </FormField>
      </Row>
    </Section>
  )
}

function Selection() {
  const { t } = useTranslation('dev')
  const [view, setView] = useState('table')
  const [mode, setMode] = useState('queue')
  return (
    <Section id="selection">
      <Row name="checkbox" center>
        <Checkbox label={t('samples.pullRequests')} />
        <Checkbox label={t('samples.issues')} defaultChecked />
        <Checkbox label={t('samples.allRepositories')} defaultChecked="indeterminate" />
        <Checkbox label={t('samples.discussions')} disabled />
        <Checkbox label={t('samples.commits')} defaultChecked disabled />
      </Row>
      <Row name="switch" center>
        <Switch label={t('samples.reviewFacts')} />
        <Switch label={t('samples.realtime')} defaultChecked />
        <Switch label={t('samples.writeBack')} disabled />
      </Row>
      <Row name="segmented" center>
        <SegmentedControl
          label={t('database.view', { ns: 'common' })}
          value={view}
          onValueChange={setView}
          options={[
            {
              value: 'table',
              label: t('database.table', { ns: 'common' }),
              icon: <Rows3 aria-hidden className={iconSm} />,
            },
            {
              value: 'board',
              label: t('database.board', { ns: 'common' }),
              icon: <Columns3 aria-hidden className={iconSm} />,
            },
            {
              value: 'calendar',
              label: t('database.calendar', { ns: 'common' }),
              icon: <Calendar aria-hidden className={iconSm} />,
            },
          ]}
        />
        <SegmentedControl
          label={t('samples.reviewMode')}
          value={mode}
          onValueChange={setMode}
          options={[
            { value: 'auto', label: t('samples.auto') },
            { value: 'queue', label: t('samples.queue') },
          ]}
        />
      </Row>
      <Row name="tabs">
        <Tabs defaultValue="members" className="w-full">
          <TabsList>
            <TabsTrigger value="members">{t('samples.members')}</TabsTrigger>
            <TabsTrigger value="levels">{t('samples.levels')}</TabsTrigger>
            <TabsTrigger value="connections">
              {t('samples.connections')} <Count value={3} />
            </TabsTrigger>
            <TabsTrigger value="tokens">{t('samples.tokens')}</TabsTrigger>
            <TabsTrigger value="billing" disabled>
              {t('samples.billing')}
            </TabsTrigger>
          </TabsList>
          {(['members', 'levels', 'connections', 'tokens'] as const).map((tab) => (
            <TabsContent key={tab} value={tab} className="text-sm text-fg-muted">
              {t('samples.tabContent', { tab: t(`samples.${tab}`) })}
            </TabsContent>
          ))}
        </Tabs>
      </Row>
    </Section>
  )
}

function Badges() {
  const { t } = useTranslation('dev')
  const check = <Check aria-hidden className={iconXs} />
  return (
    <Section id="badges">
      <Row name="level" center>
        {LEVELS.map((level) => (
          <LevelBadge key={level} level={level} />
        ))}
        <span className="ml-4 inline-flex items-center gap-1.5 text-xs text-fg-subtle">
          Jira
          <DotSeparator />
          Oct 14
          <DotSeparator />
          <LevelBadge level="restricted" plain />
        </span>
      </Row>
      <Row name="status" center>
        {STATUSES.map((status) => (
          <StatusBadge key={status} status={status} />
        ))}
      </Row>
      <Row name="source" center>
        {SOURCE_KINDS.map((source) => (
          <SourceTag key={source} source={source} />
        ))}
      </Row>
      <Row name="label" center>
        <Badge>{t('samples.admin')}</Badge>
        <Badge tone="success" icon={check}>
          {t('samples.verified')}
        </Badge>
        <Badge tone="warning">{t('samples.pendingReview')}</Badge>
        <Badge tone="danger">{t('samples.syncFailed')}</Badge>
        <Badge tone="info">{t('samples.readOnlyToken')}</Badge>
        <AutoExtractedBadge />
      </Row>
      <Row name="count" center>
        <Count value={3} />
        <Count value={48} />
        <Count value={12} tone="accent" />
        <Count value={140} tone="accent" />
      </Row>
      <Row name="chip" center>
        <Chip>
          <User aria-hidden className={iconSm} />
          {t('samples.owner')}
        </Chip>
        <Chip className="bg-subtle">
          <Calendar aria-hidden className={iconSm} />
          {t('samples.dueDate')}
        </Chip>
        <Chip pressed>{t('samples.mine')}</Chip>
        <RemovableChip onRemove={() => {}}>{t('samples.statusFilter')}</RemovableChip>
        <Chip className="pl-0.75">
          <Avatar name="Atlas Platform" identity={1} size="xs" shape="square" decorative />
          Atlas Platform
          <ChevronDown aria-hidden className={cn(iconSm, '-ml-0.5 text-fg-subtle')} />
        </Chip>
      </Row>
    </Section>
  )
}

function Citations() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  return (
    <Section id="citations">
      <Row name="citation" center>
        <div className="flex flex-wrap items-start gap-x-5 gap-y-4 text-lg">
          <Demo state={s('default')}>
            <Citation memory={jiraIssue} href={jiraIssue.url} />
          </Demo>
          <Demo state={s('hover')}>
            <CitationChip
              source="slack"
              citeKey="#atlas-auth"
              title="Pilot kickoff thread"
              href="#citations"
              className="border-border-strong bg-muted"
            />
          </Demo>
          <Demo state={s('focus')}>
            <CitationChip
              source="drive"
              citeKey="Q4 security review.pdf"
              href="#citations"
              className={focusRing}
            />
          </Demo>
          <Demo state={s('noAccess')}>
            <CitationUnavailable />
          </Demo>
        </div>
      </Row>
      <Row name="preview">
        <div className="w-full rounded-md border border-border px-5 py-4 text-lg leading-relaxed">
          <CitationPeek
            memory={pullRequest}
            lead="The provider itself already lives in"
            after="."
          />
        </div>
      </Row>
    </Section>
  )
}

function People() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  const crowd = [
    people.marta,
    people.luca,
    people.sara,
    { name: 'Dario Neri', initials: 'DN', identity: 4 as const },
    { name: 'Elena Fontana' },
    { name: 'Paolo Ricci' },
    { name: 'Irene Gallo' },
  ]
  return (
    <Section id="people">
      <Row name="avatar" center>
        <Demo state="18">
          <Avatar name="Marta" identity={1} size="xs" />
        </Demo>
        <Demo state="20">
          <Avatar {...people.luca} size="sm" />
        </Demo>
        <Demo state="24">
          <Avatar {...people.gabriele} />
        </Demo>
        <Demo state="32">
          <Avatar {...people.sara} size="lg" />
        </Demo>
        <Demo state={s('project')}>
          <Avatar name="Atlas Platform" identity={1} shape="square" />
        </Demo>
        <Demo state={s('project')}>
          <Avatar name="Mobile App" identity={4} shape="square" />
        </Demo>
        <Demo state={s('identities')}>
          <span className="inline-flex gap-1">
            {([1, 2, 3, 4, 5, 6] as Identity[]).map((identity) => (
              <Avatar
                key={identity}
                name={String(identity)}
                initials=""
                identity={identity}
                size="sm"
              />
            ))}
          </span>
        </Demo>
      </Row>
      <Row name="presence" center>
        <Presence
          people={[people.marta, people.luca]}
          label={t('presence.editing', { ns: 'common', count: 2 })}
        />
        <Presence people={crowd} label={t('presence.viewing', { ns: 'common', count: 7 })} />
        <Presence people={[people.gabriele]} label={t('presence.onlyYou', { ns: 'common' })} />
      </Row>
    </Section>
  )
}

function Overlays() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  const [dialogStage, setDialogStage] = useState<HTMLDivElement | null>(null)
  const [toastOpen, setToastOpen] = useState(false)
  const staticItem = (icon: ReactNode, label: string, extra?: ReactNode, classes?: string) => (
    <div className={cn(menuItemClasses, 'cursor-default', classes)}>
      {icon}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {extra}
    </div>
  )
  return (
    <Section id="overlays">
      <Row name="menu">
        {/* Static depictions of open menus; the trigger below opens the real one. */}
        <div aria-hidden className={cn(menuSurfaceClasses, 'w-54')}>
          {staticItem(<LinkIcon />, t('samples.copyLink'), <Kbd>{modKeyLabel()}L</Kbd>)}
          {staticItem(<Star />, t('samples.addFavourite'), null, 'bg-muted')}
          {staticItem(
            <Shield />,
            t('samples.changeLevel'),
            <span className="text-fg-subtle">{t('levels.internal', { ns: 'common' })}</span>,
          )}
          <div data-disabled="" className={cn(menuItemClasses, 'cursor-default')}>
            <Share />
            <span>{t('samples.exportPdf')}</span>
          </div>
          <div className={menuSeparatorClasses} />
          {staticItem(
            <Trash2 />,
            t('samples.deletePage'),
            null,
            'text-danger-text [&>svg]:text-danger-text',
          )}
        </div>
        <div aria-hidden className={cn(menuSurfaceClasses, 'w-54')}>
          <div className={menuLabelClasses}>{t('shell.workspaces', { ns: 'common' })}</div>
          {staticItem(
            <Avatar name="Acme Corp" identity={6} size="xs" shape="square" decorative />,
            'Acme Corp',
            <Check className="text-fg-subtle" />,
          )}
          {staticItem(
            <Avatar
              name={t('samples.personal')}
              identity={5}
              size="xs"
              shape="square"
              decorative
            />,
            t('samples.personal'),
          )}
          <div className={menuSeparatorClasses} />
          {staticItem(<Plus />, t('shell.newWorkspace', { ns: 'common' }))}
        </div>
        <Demo state={s('live')}>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                variant="secondary"
                size="md"
                label={t('samples.pageActions')}
                icon={<Ellipsis aria-hidden />}
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <DropdownMenuItem icon={<LinkIcon aria-hidden />} shortcut={`${modKeyLabel()}L`}>
                {t('samples.copyLink')}
              </DropdownMenuItem>
              <DropdownMenuItem icon={<Star aria-hidden />}>
                {t('samples.addFavourite')}
              </DropdownMenuItem>
              <DropdownMenuItem
                icon={<Shield aria-hidden />}
                end={t('levels.internal', { ns: 'common' })}
              >
                {t('samples.changeLevel')}
              </DropdownMenuItem>
              <DropdownMenuItem icon={<Share aria-hidden />} disabled>
                {t('samples.exportPdf')}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<Trash2 aria-hidden />} danger>
                {t('samples.deletePage')}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </Demo>
      </Row>
      <Row name="dialog">
        <div
          ref={setDialogStage}
          className="relative grid w-full place-items-center rounded-md bg-overlay px-5 py-10"
        >
          {dialogStage ? (
            <Dialog open modal={false}>
              <DialogContent
                container={dialogStage}
                onOpenAutoFocus={(event) => event.preventDefault()}
                onInteractOutside={(event) => event.preventDefault()}
                className="static translate-x-0 translate-y-0"
              >
                <DialogHeader title={t('samples.dialogTitle')} />
                <DialogBody>
                  <DialogDescription>{t('samples.dialogBody')}</DialogDescription>
                </DialogBody>
                <DialogFooter>
                  <Button>{t('samples.cancel')}</Button>
                  <Button variant="primary">{t('samples.dialogTrigger')}</Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          ) : null}
        </div>
        <Demo state={s('live')}>
          <Dialog>
            <DialogTrigger asChild>
              <Button>{t('samples.dialogTrigger')}</Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader title={t('samples.dialogTitle')} />
              <DialogBody>
                <DialogDescription>{t('samples.dialogBody')}</DialogDescription>
              </DialogBody>
              <DialogFooter>
                <Button>{t('samples.cancel')}</Button>
                <Button variant="primary">{t('samples.dialogTrigger')}</Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </Demo>
      </Row>
      <Row name="popover">
        <Demo state={s('live')}>
          <Popover>
            <PopoverTrigger asChild>
              <Button>{t('samples.popoverTrigger')}</Button>
            </PopoverTrigger>
            <PopoverContent>
              <p className="font-semibold">{t('samples.popoverTitle')}</p>
              <p className="mt-1 text-fg-muted">{t('samples.popoverBody')}</p>
            </PopoverContent>
          </Popover>
        </Demo>
      </Row>
      <Row name="toast">
        <ToastProvider duration={Infinity}>
          <Toast
            open
            title={t('samples.factApproved')}
            action={{ label: t('samples.undo'), onClick: () => {} }}
          />
          <Toast
            open
            tone="error"
            title={t('samples.syncStopped')}
            description={t('samples.tokenExpired')}
            action={{ label: t('samples.reconnect'), onClick: () => {} }}
          />
          <Toast
            open={toastOpen}
            onOpenChange={setToastOpen}
            duration={5000}
            title={t('samples.factApproved')}
            action={{ label: t('samples.undo'), onClick: () => setToastOpen(false) }}
          />
          <ToastViewport className="static w-90 max-w-full" />
          <Demo state={s('live')}>
            <Button onClick={() => setToastOpen(true)}>{t('samples.showToast')}</Button>
          </Demo>
        </ToastProvider>
      </Row>
      <Row name="tooltip" center>
        <div className="flex items-end gap-5 pt-9">
          <span className="flex w-25.5 justify-center">
            <Tooltip content={t('samples.newChat')} shortcut={`${modKeyLabel()}J`} open>
              <button
                type="button"
                aria-label={t('samples.newChat')}
                className={buttonVariants({
                  variant: 'ghost',
                  size: 'sm',
                  iconOnly: true,
                  className: 'bg-muted text-fg',
                })}
              >
                <SquarePen aria-hidden />
              </button>
            </Tooltip>
          </span>
          <span className="flex w-57 justify-center">
            <Tooltip content={t('samples.syncTooltip')} open>
              <span tabIndex={0} className="rounded-xs">
                <SourceTag source="github" />
              </span>
            </Tooltip>
          </span>
        </div>
      </Row>
    </Section>
  )
}

function TableSection() {
  const { t, i18n } = useTranslation()
  const { t: td } = useTranslation('dev')
  const date = (iso: string) => formatDate(iso, i18n.language)
  return (
    <Section id="table">
      <Row name="table" wide>
        <div className="w-full">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead icon={<Type aria-hidden />}>{t('database.name')}</TableHead>
                  <TableHead icon={<CircleDot aria-hidden />}>{t('database.status')}</TableHead>
                  <TableHead icon={<User aria-hidden />}>{t('database.owner')}</TableHead>
                  <TableHead icon={<Shield aria-hidden />}>{t('database.level')}</TableHead>
                  <TableHead icon={<Calendar aria-hidden />} sort="ascending">
                    {t('database.due')}
                  </TableHead>
                  <TableHead icon={<Hash aria-hidden />} numeric>
                    {t('database.estimate')}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                <TableRow>
                  <TableCell>
                    <CellTitle icon={<FileText aria-hidden />}>Session service migration</CellTitle>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status="done" />
                  </TableCell>
                  <TableCell>
                    <CellPerson person={people.gabriele} />
                  </TableCell>
                  <TableCell>
                    <LevelBadge level="internal" />
                  </TableCell>
                  <TableCell variant="date">{date('2026-11-04')}</TableCell>
                  <TableCell variant="num">8 d</TableCell>
                </TableRow>
                <TableRow className="bg-subtle">
                  <TableCell>
                    <CellTitle icon={<FileText aria-hidden />}>Okta SSO via OIDC</CellTitle>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status="progress" />
                  </TableCell>
                  <TableCell>
                    <CellPerson person={people.marta} />
                  </TableCell>
                  <TableCell>
                    <LevelBadge level="restricted" />
                  </TableCell>
                  <TableCell variant="soon">{date('2026-11-28')}</TableCell>
                  <TableCell variant="num">12 d</TableCell>
                </TableRow>
                <TableRow selected>
                  <TableCell>
                    <CellTitle icon={<FileText aria-hidden />}>Local login with passkeys</CellTitle>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status="planned" />
                  </TableCell>
                  <TableCell>
                    <CellPerson person={people.luca} />
                  </TableCell>
                  <TableCell>
                    <LevelBadge level="internal" />
                  </TableCell>
                  <TableCell variant="date">{date('2026-12-12')}</TableCell>
                  <TableCell variant="num">5 d</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>
                    <CellTitle icon={<FileText aria-hidden />}>Admin audit log</CellTitle>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status="blocked" />
                  </TableCell>
                  <TableCell>
                    <CellEmpty>{t('database.unassigned')}</CellEmpty>
                  </TableCell>
                  <TableCell>
                    <LevelBadge level="confidential" />
                  </TableCell>
                  <TableCell variant="date">{date('2027-01-15')}</TableCell>
                  <TableCell variant="num">
                    <CellEmpty>–</CellEmpty>
                  </TableCell>
                </TableRow>
                <TableRow aria-busy>
                  {['w-42', 'w-18', 'w-26', 'w-16', 'w-20', 'ml-auto w-7'].map((width) => (
                    <TableCell key={width}>
                      <Skeleton className={width} />
                    </TableCell>
                  ))}
                </TableRow>
              </TableBody>
            </Table>
          </div>
          <TableAddRow>{t('database.newItem')}</TableAddRow>
          <p className="mt-1.5 text-xs font-medium text-fg-subtle">{td('states.tableRows')}</p>
        </div>
      </Row>
    </Section>
  )
}

function Feedback() {
  const { t } = useTranslation('dev')
  const s = (key: keyof typeof devEn.states) => t(`states.${key}`)
  return (
    <Section id="feedback">
      <Row name="callout" stack>
        <div className="grid w-full gap-4 text-lg">
          <Callout tone="decision" label={t('callout.decision', { ns: 'common' })}>
            {t('samples.decisionText')}
          </Callout>
          <Callout tone="note" label={t('callout.note', { ns: 'common' })}>
            {t('samples.noteText')}
          </Callout>
          <Callout tone="warning" label={t('callout.risk', { ns: 'common' })}>
            {t('samples.riskText')}
          </Callout>
        </div>
      </Row>
      <Row name="empty">
        <EmptyState
          icon={GitFork}
          title={t('samples.emptyTitle')}
          description={t('samples.emptyText')}
          actions={
            <>
              <Button variant="primary">
                <Plus aria-hidden className={iconSm} />
                {t('samples.addSource')}
              </Button>
              <Button>{t('samples.writeFact')}</Button>
            </>
          }
        />
      </Row>
      <Row name="loading" center>
        <Demo state={s('spinner')}>
          <Spinner label />
        </Demo>
        <Demo state={s('skeleton')} className="w-48">
          <span className="grid w-full gap-2">
            <Skeleton className="w-full" />
            <Skeleton className="w-3/4" />
          </span>
        </Demo>
        <Demo state={s('kbd')}>
          <span className="inline-flex gap-1">
            <Kbd>{modKeyLabel()}K</Kbd>
            <Kbd>esc</Kbd>
            <Kbd>↵</Kbd>
          </span>
        </Demo>
      </Row>
    </Section>
  )
}

function Chat() {
  const { t, i18n } = useTranslation()
  const stage = 'w-(--panel-width) max-w-full rounded-md border border-border bg-panel p-4'
  return (
    <Section id="chat">
      <Row name="userMessage">
        <div className={cn(stage, 'flex flex-col')}>
          <UserMessage>{conversation.question}</UserMessage>
        </div>
      </Row>
      <Row name="assistant">
        <div className={stage}>
          <AssistantMessage
            author="Syna"
            trail={
              <>
                <GitFork aria-hidden />
                {t('ask.trail', { memories: 14, sources: 2 })}
              </>
            }
          >
            <p>
              The deadline moved from November 14 to November 28 because Okta users were stuck in a
              redirect loop during the enterprise{' '}
              <span className="whitespace-nowrap">
                pilot <CitationRef index={1} href="#chat" />.
              </span>{' '}
              The team chose to ship the new OIDC provider alongside local{' '}
              <span className="whitespace-nowrap">
                login <CitationRef index={2} href="#chat" />.
              </span>
            </p>
          </AssistantMessage>
        </div>
      </Row>
      <Row name="sourceItem">
        <div className={stage}>
          <SourceList count={3} className="mt-0 border-t-0 pt-0">
            {conversation.sources.map((memory, index) => (
              <SourceItem
                key={memory.citeKey}
                href={memory.url}
                index={index + 1}
                source={memory.source}
                citeKey={memory.citeKey}
                title={memory.title}
                date={formatDate(memory.date, i18n.language, false)}
                level={memory.level}
                className={index === 1 ? 'bg-muted' : undefined}
              />
            ))}
            <SourceItem
              href="#chat"
              index={3}
              source="mail"
              citeKey="Re: pilot timeline"
              title="from Sara Conti"
              date={formatDate('2026-10-23', i18n.language, false)}
              level="restricted"
            />
          </SourceList>
        </div>
      </Row>
      <Row name="composer">
        <div className={stage}>
          <Composer
            placeholder={t('ask.placeholder', { scope: 'Atlas Platform' })}
            defaultValue={t('samples.composerText', { ns: 'dev' })}
            className="border-focus ring-3 ring-focus-soft"
            onSubmit={() => {}}
          />
        </div>
      </Row>
    </Section>
  )
}

function ShellPieces() {
  const { t } = useTranslation()
  return (
    <div className="h-160 w-(--sidebar-width) overflow-hidden rounded-md bg-canvas [--stack-ring:var(--color-canvas)]">
      <div className="flex h-full flex-col">
        <Sidebar
          workspace={workspace}
          nav={[
            {
              id: 'home',
              label: t('nav.home'),
              icon: <CircleDot aria-hidden />,
              href: navTargets.home,
            },
            {
              id: 'review',
              label: t('nav.review'),
              icon: <Flag aria-hidden />,
              href: navTargets.review,
              count: 12,
              current: true,
            },
          ]}
          projects={projects}
          onCreateProject={() => {}}
          sources={[
            ...sources,
            { id: 'mail', name: 'Mail', kind: 'mail', href: '#', sync: { state: 'error' } },
          ]}
          onAddSource={() => {}}
          user={{ ...user, role: t('roles.admin') }}
        />
      </div>
    </div>
  )
}

/** A living component sheet for comparison with design/reference/components.html. */
export function ComponentsPage() {
  const { t } = useTranslation('dev')
  const { resolvedTheme, setTheme } = useTheme()
  const next = resolvedTheme === 'dark' ? 'light' : 'dark'
  return (
    <div className="grid min-h-dvh grid-cols-1 items-start bg-canvas lg:grid-cols-[var(--sidebar-width)_minmax(0,1fr)]">
      <aside className="flex flex-col p-2 lg:sticky lg:top-0 lg:h-dvh">
        <div className="flex h-10 items-center gap-2 px-2 font-display text-lg font-semibold tracking-heading">
          <MarkTile />
          Syna
        </div>
        <nav aria-label={t('index')} className="mt-3 hidden gap-px lg:grid">
          {SECTIONS.map((id) => (
            <a
              key={id}
              href={`#${id}`}
              className="flex h-(--row-height) items-center rounded-sm border border-transparent px-2 text-sm font-medium text-fg-muted hover:bg-canvas-hover hover:text-fg"
            >
              {t(`sections.${id}`)}
            </a>
          ))}
        </nav>
        <div className="mt-auto hidden items-center justify-between p-2 text-xs text-fg-subtle lg:flex">
          {t('theme')}
          <IconButton
            label={t(next === 'dark' ? 'shell.switchToDark' : 'shell.switchToLight', {
              ns: 'common',
            })}
            icon={next === 'dark' ? <Moon aria-hidden /> : <Sun aria-hidden />}
            onClick={() => setTheme(next)}
            className="hover:not-disabled:bg-canvas-hover"
          />
        </div>
      </aside>
      <main className="m-2 rounded-lg border border-border-canvas bg-surface px-4 pt-6 pb-10 sm:px-12 sm:pt-12 sm:pb-16 lg:ml-0">
        <div className="max-w-250">
          <h1 className="font-display text-4xl leading-tight font-bold tracking-display">
            {t('title')}
          </h1>
          <p className="mt-2 max-w-[62ch] text-lg leading-relaxed text-fg-muted">{t('lead')}</p>
          <Foundations />
          <Buttons />
          <Inputs />
          <Selection />
          <Badges />
          <Citations />
          <People />
          <Overlays />
          <TableSection />
          <Feedback />
          <Chat />
          <Section id="sidebar">
            <Row name="sidebar">
              <ShellPieces />
            </Row>
          </Section>
        </div>
      </main>
    </div>
  )
}
