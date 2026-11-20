import {
  Bell,
  BellOff,
  Bot,
  ChevronDown,
  LogOut,
  ServerCog,
  Settings,
  SlidersHorizontal,
  Smile,
  UserRound,
  Users,
  X,
} from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import type { Identity } from '@/components/ui/Avatar'
import { veilClasses } from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
  menuItemClasses,
  menuLabelClasses,
  menuSeparatorClasses,
} from '@/components/ui/DropdownMenu'
import { ModalLayer } from '@/components/ui/layer'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { useShell } from '@/features/shell/ShellContext'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { TEXT_SIZES } from '@/lib/textSize'
import type { TextSize } from '@/lib/textSize'
import { useTheme } from '@/lib/theme'
import type { ThemePreference, TransparencyPreference } from '@/lib/theme'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useChooseLanguage } from '../language'
import { useTextSize } from '../textSize'
import { useClearStatus, useMyStatus, usePauseNotifications, useSetAway } from './api'
import { menuState } from './menuState'
import { PauseDialog } from './PauseDialog'
import { DEFAULT_STATUS_EMOJI, StatusEmoji, untilText, useStatusLine } from './PersonStatus'
import { StatusDialog } from './StatusDialog'
import { browserTimeZone, PAUSE_FOR, pauseUntil } from './time'
import type { PauseFor } from './time'

export interface UserMenuProps {
  user: { name: string; role: string; identity?: Identity; userId?: string }
  onOpenSettings?: () => void
  /** For a member who manages nothing: the people of the workspace and connecting an agent. */
  onOpenPeople?: () => void
  onOpenAgents?: () => void
  onOpenAccount?: () => void
  onSignOut?: () => void
}

/** Ticks every half minute, so a status or a pause that ends leaves the menu on time. */
function useNow(): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 30_000)
    return () => window.clearInterval(timer)
  }, [])
  return now
}

/** Everything the two forms of the menu (a menu, a phone sheet) show and do. */
function useAccountMenu(props: UserMenuProps) {
  const { t, i18n } = useTranslation('account')
  const notify = useToast()
  const navigate = useNavigate()
  const now = useNow()
  const me = useMe().data
  const shown = useMyStatus(Boolean(me))
  const state = menuState(shown.data, now)
  const setAway = useSetAway()
  const clearStatus = useClearStatus()
  const pause = usePauseNotifications()
  const [dialog, setDialog] = useState<'status' | 'pause' | null>(null)
  const failed = (title: string) => (error: unknown) =>
    notify({ tone: 'error', title, description: errorMessage(error) })
  const pausedText = state.pausedUntil
    ? untilText(t, state.pausedUntil.toISOString(), i18n.language)
    : ''

  return {
    ...props,
    state,
    loading: shown.isPending && Boolean(me),
    isInstanceAdmin: Boolean(me?.user.is_instance_admin),
    pausedText,
    dialog,
    setDialog,
    toggleAway: () =>
      setAway.mutate(state.presence === 'active', {
        onSuccess: (next) => notify({ title: next.away ? t('menu.nowAway') : t('menu.nowActive') }),
        onError: failed(t('menu.awayFailed')),
      }),
    clearStatus: () =>
      clearStatus.mutate(undefined, {
        onSuccess: () => notify({ title: t('status.cleared') }),
        onError: failed(t('status.clearFailed')),
      }),
    pauseFor: (choice: PauseFor) => {
      const until = pauseUntil(choice, new Date(), browserTimeZone())
      pause.mutate(until, {
        onSuccess: () =>
          notify({
            title: t('menu.pausedToast', {
              until: untilText(t, until.toISOString(), i18n.language),
            }),
          }),
        onError: failed(t('menu.pauseFailed')),
      })
    },
    resume: () =>
      pause.mutate(null, {
        onSuccess: () => notify({ title: t('menu.resumedToast') }),
        onError: failed(t('menu.pauseFailed')),
      }),
    openAdministration: () => void navigate(paths.admin()),
    openNotificationSettings: () => void navigate(paths.notificationSettings),
  }
}

type AccountMenu = ReturnType<typeof useAccountMenu>

/*
 * On a phone the sheet lives in the shell, beside the drawer that holds the account row: the
 * drawer closes as the sheet opens, as for the other phone menus, and closing the sheet
 * returns to the page.
 */
let phoneSheetOpen = false
const phoneSheetListeners = new Set<() => void>()

function setPhoneSheetOpen(open: boolean) {
  phoneSheetOpen = open
  for (const listener of phoneSheetListeners) listener()
}

function subscribePhoneSheet(listener: () => void) {
  phoneSheetListeners.add(listener)
  return () => {
    phoneSheetListeners.delete(listener)
  }
}

const usePhoneSheetOpen = () => useSyncExternalStore(subscribePhoneSheet, () => phoneSheetOpen)

/** The account row at the bottom of the sidebar and the menu it opens, as in a chat app. */
export function UserMenu(props: UserMenuProps) {
  const menu = useAccountMenu(props)
  const phone = useMediaQuery(PHONE)
  const { setSidebarOpen } = useShell()
  const sheetOpen = usePhoneSheetOpen()
  const [open, setOpen] = useState(false)

  return (
    <div className="flex shrink-0 items-center border-t border-glass-divider p-2 text-sm">
      {phone ? (
        <AccountRow
          menu={menu}
          expanded={sheetOpen}
          onClick={() => {
            setSidebarOpen(false)
            setPhoneSheetOpen(true)
          }}
        />
      ) : (
        <DropdownMenu open={open} onOpenChange={setOpen}>
          <DropdownMenuTrigger asChild>
            <AccountRow menu={menu} expanded={open} />
          </DropdownMenuTrigger>
          <AccountDropdown menu={menu} />
        </DropdownMenu>
      )}
      {menu.dialog === 'status' ? <StatusDialog onClose={() => menu.setDialog(null)} /> : null}
      {menu.dialog === 'pause' ? <PauseDialog onClose={() => menu.setDialog(null)} /> : null}
    </div>
  )
}

/** The phone's account sheet and the dialogs it opens, mounted by the shell outside the drawer. */
export function UserMenuSheet(props: UserMenuProps) {
  const menu = useAccountMenu(props)
  const phone = useMediaQuery(PHONE)
  const open = usePhoneSheetOpen()
  if (!phone) return null
  return (
    <>
      <AccountSheet menu={menu} open={open} onOpenChange={setPhoneSheetOpen} />
      {menu.dialog === 'status' ? <StatusDialog onClose={() => menu.setDialog(null)} /> : null}
      {menu.dialog === 'pause' ? <PauseDialog onClose={() => menu.setDialog(null)} /> : null}
    </>
  )
}

/** Avatar with the person's own dot: active or away, and the "z" while paused. */
function OwnAvatar({
  menu,
  size = 'md',
  ring,
}: {
  menu: AccountMenu
  size?: 'md' | 'lg'
  ring?: string
}) {
  return (
    <span className="relative inline-flex shrink-0">
      <Avatar
        name={menu.user.name}
        userId={menu.user.userId}
        identity={menu.user.identity}
        size={size}
        decorative
      />
      <PresenceDot
        presence={menu.state.presence === 'away' ? 'away' : 'online'}
        paused={Boolean(menu.state.pausedUntil)}
        className={cn('absolute -right-0.5 -bottom-0.5', ring)}
      />
    </span>
  )
}

function AccountRow({
  menu,
  expanded,
  ...props
}: {
  menu: AccountMenu
  expanded: boolean
  onClick?: () => void
}) {
  const { t } = useTranslation('account')
  const line = useStatusLine()
  const { state, user } = menu
  const label = [
    user.name,
    state.presence === 'away' ? t('menu.away') : t('menu.active'),
    state.status ? line(state.status, { emoji: false }) : '',
    state.pausedUntil ? t('menu.pausedUntil', { until: menu.pausedText }) : '',
  ]
    .filter(Boolean)
    .join(', ')
  return (
    <button
      type="button"
      aria-label={t('menu.label', { details: label })}
      aria-haspopup={props.onClick ? 'dialog' : 'menu'}
      aria-expanded={expanded}
      {...props}
      className={cn(
        'flex h-9 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-sm px-1.5 text-left',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active',
        'focus-visible:shadow-focus focus-visible:outline-none data-[state=open]:bg-glass-active',
      )}
    >
      <OwnAvatar menu={menu} />
      <span className="min-w-0 flex-1 leading-tight">
        <span className="flex min-w-0 items-center gap-1.5">
          <b className="min-w-0 truncate font-semibold">{user.name}</b>
          {state.status ? <StatusEmoji status={state.status} /> : null}
        </span>
        <span className="block truncate text-xs text-fg-subtle">{user.role}</span>
      </span>
      <ChevronDown aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
    </button>
  )
}

function MenuHeader({ menu }: { menu: AccountMenu }) {
  const { t } = useTranslation('account')
  return (
    <div className="flex items-center gap-2.5 px-2 pt-1.5 pb-2">
      <OwnAvatar menu={menu} size="lg" ring="[--dot-ring:var(--color-raised)]" />
      <span className="min-w-0 flex-1 leading-tight">
        <b className="block truncate font-semibold">{menu.user.name}</b>
        <span className="block truncate text-xs text-fg-subtle">
          {menu.state.presence === 'away' ? t('menu.away') : t('menu.active')}
          {menu.state.pausedUntil ? ` · ${t('menu.pausedUntil', { until: menu.pausedText })}` : ''}
        </span>
      </span>
    </div>
  )
}

/** The icon of the away item: the dot the person will show. */
function DotIcon({ presence }: { presence: 'online' | 'away' }) {
  return (
    <span aria-hidden className="grid size-4 place-items-center">
      <PresenceDot presence={presence} className="[--dot-ring:transparent]" />
    </span>
  )
}

function EmojiIcon({ emoji }: { emoji: string }) {
  return (
    <span aria-hidden className="grid size-4 place-items-center text-sm leading-none">
      {emoji}
    </span>
  )
}

function AccountDropdown({ menu }: { menu: AccountMenu }) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { theme, setTheme, transparency, setTransparency } = useTheme()
  const chooseLanguage = useChooseLanguage()
  const [textSize, chooseTextSize] = useTextSize()
  const line = useStatusLine()
  const { state } = menu

  return (
    <DropdownMenuContent side="top" align="start" className="w-68 max-w-[calc(100vw-1rem)]">
      <MenuHeader menu={menu} />
      {state.status ? (
        <>
          <DropdownMenuItem
            icon={<EmojiIcon emoji={state.status.emoji || DEFAULT_STATUS_EMOJI} />}
            onSelect={() => menu.setDialog('status')}
            className="h-auto py-1.5"
          >
            <span className="block truncate">{state.status.text || t('menu.statusSet')}</span>
            {state.status.expires_at ? (
              <span className="block truncate text-xs font-normal text-fg-subtle">
                {line({ ...state.status, text: '' })}
              </span>
            ) : null}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<X aria-hidden />} onSelect={menu.clearStatus}>
            {t('status.clear')}
          </DropdownMenuItem>
        </>
      ) : (
        <DropdownMenuItem icon={<Smile aria-hidden />} onSelect={() => menu.setDialog('status')}>
          {t('menu.updateStatus')}
        </DropdownMenuItem>
      )}
      <DropdownMenuItem
        icon={<DotIcon presence={state.presence === 'active' ? 'away' : 'online'} />}
        onSelect={menu.toggleAway}
      >
        {state.presence === 'active' ? t('menu.setAway') : t('menu.setActive')}
      </DropdownMenuItem>
      <DropdownMenuSub>
        <DropdownMenuSubTrigger
          icon={state.pausedUntil ? <BellOff aria-hidden /> : <Bell aria-hidden />}
          end={state.pausedUntil ? menu.pausedText : undefined}
        >
          {state.pausedUntil ? t('menu.paused') : t('menu.pause')}
        </DropdownMenuSubTrigger>
        <DropdownMenuSubContent className="w-60">
          {state.pausedUntil ? (
            <>
              <DropdownMenuLabel>
                {t('menu.pausedUntil', { until: menu.pausedText })}
              </DropdownMenuLabel>
              <DropdownMenuItem icon={<Bell aria-hidden />} onSelect={menu.resume}>
                {t('menu.resume')}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>{t('menu.pauseInstead')}</DropdownMenuLabel>
            </>
          ) : null}
          {PAUSE_FOR.map((choice) => (
            <DropdownMenuItem key={choice} onSelect={() => menu.pauseFor(choice)}>
              {t(`menu.pauseFor.${choice}`)}
            </DropdownMenuItem>
          ))}
          <DropdownMenuItem onSelect={() => menu.setDialog('pause')}>
            {t('menu.pauseFor.custom')}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            icon={<SlidersHorizontal aria-hidden />}
            onSelect={menu.openNotificationSettings}
          >
            {t('menu.notificationSettings')}
          </DropdownMenuItem>
        </DropdownMenuSubContent>
      </DropdownMenuSub>
      <DropdownMenuSeparator />
      {menu.onOpenAccount ? (
        <DropdownMenuItem icon={<UserRound aria-hidden />} onSelect={menu.onOpenAccount}>
          {t('menu.profile')}
        </DropdownMenuItem>
      ) : null}
      <DropdownMenuSub>
        <DropdownMenuSubTrigger icon={<SlidersHorizontal aria-hidden />}>
          {tCommon('shell.preferences')}
        </DropdownMenuSubTrigger>
        <DropdownMenuSubContent className="w-56">
          <DropdownMenuLabel>{tCommon('theme.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={theme}
            onValueChange={(value) => setTheme(value as ThemePreference)}
          >
            {(['light', 'dark', 'system'] as const).map((option) => (
              <DropdownMenuRadioItem key={option} value={option}>
                {tCommon(`theme.${option}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>{tCommon('transparency.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={transparency}
            onValueChange={(value) => setTransparency(value as TransparencyPreference)}
          >
            {(['system', 'reduced'] as const).map((option) => (
              <DropdownMenuRadioItem key={option} value={option}>
                {tCommon(`transparency.${option}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>{tCommon('textSize.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={String(textSize)}
            onValueChange={(value) => chooseTextSize(Number(value) as TextSize)}
          >
            {TEXT_SIZES.map((option) => (
              <DropdownMenuRadioItem key={option} value={String(option)}>
                {tCommon('textSize.option', { percent: option })}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>{tCommon('language.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={i18n.resolvedLanguage ?? 'en'}
            onValueChange={(value) => chooseLanguage(value as Language)}
          >
            {SUPPORTED_LANGUAGES.map((language) => (
              <DropdownMenuRadioItem key={language} value={language} lang={language}>
                {tCommon(`language.${language}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuSubContent>
      </DropdownMenuSub>
      {menu.onOpenSettings ? (
        <DropdownMenuItem icon={<Settings aria-hidden />} onSelect={menu.onOpenSettings}>
          {tCommon('shell.settings')}
        </DropdownMenuItem>
      ) : null}
      {menu.onOpenPeople ? (
        <DropdownMenuItem icon={<Users aria-hidden />} onSelect={menu.onOpenPeople}>
          {tShell('people')}
        </DropdownMenuItem>
      ) : null}
      {menu.onOpenAgents ? (
        <DropdownMenuItem icon={<Bot aria-hidden />} onSelect={menu.onOpenAgents}>
          {tShell('agents')}
        </DropdownMenuItem>
      ) : null}
      {menu.isInstanceAdmin ? (
        <DropdownMenuItem icon={<ServerCog aria-hidden />} onSelect={menu.openAdministration}>
          {t('menu.administration')}
        </DropdownMenuItem>
      ) : null}
      {menu.onSignOut ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<LogOut aria-hidden />} onSelect={menu.onSignOut}>
            {tCommon('shell.signOut')}
          </DropdownMenuItem>
        </>
      ) : null}
    </DropdownMenuContent>
  )
}

// --- On a phone: a sheet ------------------------------------------------------

const sheetClasses = cn(
  'glass-modal fixed inset-x-(--shell-gap) bottom-(--shell-gap) z-(--z-modal) flex max-h-[calc(100dvh-4.5rem)] flex-col overflow-y-auto rounded-xl p-1.5 pt-4 text-sm text-fg outline-none',
  'before:absolute before:top-1.5 before:left-1/2 before:h-1 before:w-9 before:-translate-x-1/2 before:rounded-full before:bg-border-control',
  'data-[state=open]:anim-sheet-up data-[state=closed]:anim-sheet-up-out',
)

const sheetItemClasses = cn(menuItemClasses, 'min-h-11 hover:bg-glass-hover')

function SheetItem({
  icon,
  end,
  onClick,
  children,
  expanded,
}: {
  icon?: ReactNode
  end?: ReactNode
  onClick: () => void
  children: ReactNode
  expanded?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-expanded={expanded}
      className={cn(sheetItemClasses, 'focus-visible:bg-glass-accent')}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {end ? <span className="truncate text-fg-subtle">{end}</span> : null}
    </button>
  )
}

function AccountSheet({
  menu,
  open,
  onOpenChange,
}: {
  menu: AccountMenu
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { theme, setTheme, transparency, setTransparency } = useTheme()
  const chooseLanguage = useChooseLanguage()
  const [textSize, chooseTextSize] = useTextSize()
  const line = useStatusLine()
  const [section, setSection] = useState<'pause' | 'preferences' | null>(null)
  const { state } = menu
  // Each choice closes the sheet, as a menu item closes its menu.
  const then = (action: () => void) => () => {
    onOpenChange(false)
    action()
  }

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (!next) setSection(null)
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content aria-describedby={undefined} className={sheetClasses}>
          <DialogPrimitive.Title className="sr-only">{t('menu.title')}</DialogPrimitive.Title>
          <ModalLayer>
            <MenuHeader menu={menu} />
            {state.status ? (
              <>
                <SheetItem
                  icon={<EmojiIcon emoji={state.status.emoji || DEFAULT_STATUS_EMOJI} />}
                  end={state.status.expires_at ? line({ ...state.status, text: '' }) : undefined}
                  onClick={then(() => menu.setDialog('status'))}
                >
                  {state.status.text || t('menu.statusSet')}
                </SheetItem>
                <SheetItem icon={<X aria-hidden />} onClick={then(menu.clearStatus)}>
                  {t('status.clear')}
                </SheetItem>
              </>
            ) : (
              <SheetItem
                icon={<Smile aria-hidden />}
                onClick={then(() => menu.setDialog('status'))}
              >
                {t('menu.updateStatus')}
              </SheetItem>
            )}
            <SheetItem
              icon={<DotIcon presence={state.presence === 'active' ? 'away' : 'online'} />}
              onClick={then(menu.toggleAway)}
            >
              {state.presence === 'active' ? t('menu.setAway') : t('menu.setActive')}
            </SheetItem>
            <SheetItem
              icon={state.pausedUntil ? <BellOff aria-hidden /> : <Bell aria-hidden />}
              end={state.pausedUntil ? menu.pausedText : undefined}
              expanded={section === 'pause'}
              onClick={() => setSection(section === 'pause' ? null : 'pause')}
            >
              {state.pausedUntil ? t('menu.paused') : t('menu.pause')}
            </SheetItem>
            {section === 'pause' ? (
              <div className="ml-6 grid">
                {state.pausedUntil ? (
                  <SheetItem icon={<Bell aria-hidden />} onClick={then(menu.resume)}>
                    {t('menu.resume')}
                  </SheetItem>
                ) : null}
                {PAUSE_FOR.map((choice) => (
                  <SheetItem key={choice} onClick={then(() => menu.pauseFor(choice))}>
                    {t(`menu.pauseFor.${choice}`)}
                  </SheetItem>
                ))}
                <SheetItem onClick={then(() => menu.setDialog('pause'))}>
                  {t('menu.pauseFor.custom')}
                </SheetItem>
                <SheetItem onClick={then(menu.openNotificationSettings)}>
                  {t('menu.notificationSettings')}
                </SheetItem>
              </div>
            ) : null}
            <div aria-hidden className={menuSeparatorClasses} />
            {menu.onOpenAccount ? (
              <SheetItem icon={<UserRound aria-hidden />} onClick={then(menu.onOpenAccount)}>
                {t('menu.profile')}
              </SheetItem>
            ) : null}
            <SheetItem
              icon={<SlidersHorizontal aria-hidden />}
              expanded={section === 'preferences'}
              onClick={() => setSection(section === 'preferences' ? null : 'preferences')}
            >
              {tCommon('shell.preferences')}
            </SheetItem>
            {section === 'preferences' ? (
              <div className="grid gap-3 px-2 py-2">
                <p className={cn(menuLabelClasses, 'px-0 pb-0')}>{tCommon('theme.label')}</p>
                <SegmentedControl<ThemePreference>
                  label={tCommon('theme.label')}
                  value={theme}
                  onValueChange={setTheme}
                  options={(['light', 'dark', 'system'] as const).map((value) => ({
                    value,
                    label: tCommon(`theme.${value}`),
                  }))}
                />
                <p className={cn(menuLabelClasses, 'px-0 pb-0')}>{tCommon('transparency.label')}</p>
                <SegmentedControl<TransparencyPreference>
                  label={tCommon('transparency.label')}
                  value={transparency}
                  onValueChange={setTransparency}
                  options={(['system', 'reduced'] as const).map((value) => ({
                    value,
                    label: tCommon(`transparency.${value}`),
                  }))}
                />
                <p className={cn(menuLabelClasses, 'px-0 pb-0')}>{tCommon('textSize.label')}</p>
                <SegmentedControl
                  label={tCommon('textSize.label')}
                  value={String(textSize)}
                  onValueChange={(value) => chooseTextSize(Number(value) as TextSize)}
                  options={TEXT_SIZES.map((value) => ({
                    value: String(value),
                    label: tCommon('textSize.option', { percent: value }),
                  }))}
                />
                <p className={cn(menuLabelClasses, 'px-0 pb-0')}>{tCommon('language.label')}</p>
                <SegmentedControl<Language>
                  label={tCommon('language.label')}
                  value={(i18n.resolvedLanguage ?? 'en') as Language}
                  onValueChange={chooseLanguage}
                  options={SUPPORTED_LANGUAGES.map((value) => ({
                    value,
                    label: <span lang={value}>{tCommon(`language.${value}`)}</span>,
                  }))}
                />
              </div>
            ) : null}
            {menu.onOpenSettings ? (
              <SheetItem icon={<Settings aria-hidden />} onClick={then(menu.onOpenSettings)}>
                {tCommon('shell.settings')}
              </SheetItem>
            ) : null}
            {menu.onOpenPeople ? (
              <SheetItem icon={<Users aria-hidden />} onClick={then(menu.onOpenPeople)}>
                {tShell('people')}
              </SheetItem>
            ) : null}
            {menu.onOpenAgents ? (
              <SheetItem icon={<Bot aria-hidden />} onClick={then(menu.onOpenAgents)}>
                {tShell('agents')}
              </SheetItem>
            ) : null}
            {menu.isInstanceAdmin ? (
              <SheetItem icon={<ServerCog aria-hidden />} onClick={then(menu.openAdministration)}>
                {t('menu.administration')}
              </SheetItem>
            ) : null}
            {menu.onSignOut ? (
              <>
                <div aria-hidden className={menuSeparatorClasses} />
                <SheetItem icon={<LogOut aria-hidden />} onClick={then(menu.onSignOut)}>
                  {tCommon('shell.signOut')}
                </SheetItem>
              </>
            ) : null}
          </ModalLayer>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
