import {
  Bell,
  BellOff,
  ChevronDown,
  LogOut,
  Server,
  Settings,
  SlidersHorizontal,
  Smile,
  SunMoon,
  X,
} from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import type { Identity } from '@/components/ui/Avatar'
import { modKeyLabel } from '@/components/ui/Kbd'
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
  menuSeparatorClasses,
} from '@/components/ui/DropdownMenu'
import { PhoneSheet, PhoneSheetItem } from '@/components/ui/PhoneSheet'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { useShell } from '@/features/shell/ShellContext'
import { cn } from '@/lib/cn'
import { inApp, servers } from '@/lib/server'
import { paths } from '@/lib/paths'
import { useTheme } from '@/lib/theme'
import type { ThemePreference } from '@/lib/theme'
import { useToast } from '@/lib/toast'
import { usePhone } from '@/lib/layout'
import { useClearStatus, useMyStatus, usePauseNotifications, useSetAway } from './api'
import { menuState } from './menuState'
import { PauseDialog } from './PauseDialog'
import { DEFAULT_STATUS_EMOJI, StatusEmoji, untilText, useStatusLine } from './PersonStatus'
import { StatusDialog } from './StatusDialog'
import { browserTimeZone, PAUSE_FOR, pauseUntil } from './time'
import type { PauseFor } from './time'

export interface UserMenuProps {
  user: { name: string; role: string; identity?: Identity; userId?: string }
  /** Settings, one place for everyone: opens on the settings of where the person is (⌘,). */
  onOpenSettings?: () => void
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
  const failed = (title: string) => (error: unknown) =>
    notify({ tone: 'error', title, description: errorMessage(error) })
  const pausedText = state.pausedUntil
    ? untilText(t, state.pausedUntil.toISOString(), i18n.language)
    : ''

  return {
    ...props,
    state,
    loading: shown.isPending && Boolean(me),
    pausedText,
    setDialog: setOpened,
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
    openNotificationSettings: () => void navigate(paths.notificationSettings),
  }
}

/** In the native app: back to the list of servers. */
const changeServer = () => void servers().activate({})

type AccountMenu = ReturnType<typeof useAccountMenu>

/*
 * On a phone the sheet lives in the shell, beside the drawer that holds the account row: the
 * drawer closes as the sheet opens, as for the other phone menus, and closing the sheet
 * returns to the page. The dialogs live there too, so they stay as the layout changes.
 */
type Opened = 'sheet' | 'status' | 'pause' | null
let opened: Opened = null
const openedListeners = new Set<() => void>()

function setOpened(next: Opened) {
  opened = next
  for (const listener of openedListeners) listener()
}

function subscribeOpened(listener: () => void) {
  openedListeners.add(listener)
  return () => {
    openedListeners.delete(listener)
  }
}

const useOpened = () => useSyncExternalStore(subscribeOpened, () => opened)

/** The account row at the bottom of the sidebar and the menu it opens, as in a chat app. */
export function UserMenu({ compact, ...props }: UserMenuProps & { compact?: boolean }) {
  const menu = useAccountMenu(props)
  const phone = usePhone()
  const { setSidebarOpen } = useShell()
  const sheetOpen = useOpened() === 'sheet'
  const [open, setOpen] = useState(false)

  return (
    <div
      className={cn(
        'flex shrink-0 items-center text-sm',
        !compact && 'border-t border-glass-divider p-2',
      )}
    >
      {phone ? (
        <AccountRow
          menu={menu}
          expanded={sheetOpen}
          onClick={() => {
            setSidebarOpen(false)
            setOpened('sheet')
          }}
        />
      ) : (
        <DropdownMenu open={open} onOpenChange={setOpen}>
          <DropdownMenuTrigger asChild>
            <AccountRow menu={menu} expanded={open} compact={compact} />
          </DropdownMenuTrigger>
          <AccountDropdown menu={menu} />
        </DropdownMenu>
      )}
    </div>
  )
}

/** The phone's account sheet and the dialogs of the menu, mounted by the shell outside the drawer. */
export function UserMenuSheet(props: UserMenuProps) {
  const menu = useAccountMenu(props)
  const phone = usePhone()
  const open = useOpened()
  return (
    <>
      {phone ? (
        <AccountSheet
          menu={menu}
          open={open === 'sheet'}
          onOpenChange={(next) => setOpened(next ? 'sheet' : null)}
        />
      ) : null}
      {open === 'status' ? <StatusDialog onClose={() => setOpened(null)} /> : null}
      {open === 'pause' ? <PauseDialog onClose={() => setOpened(null)} /> : null}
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
  compact,
  ...props
}: {
  menu: AccountMenu
  expanded: boolean
  compact?: boolean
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
        compact ? 'size-10 justify-center pointer-coarse:size-11' : 'pointer-coarse:h-11',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active',
        'focus-visible:shadow-focus focus-visible:outline-none data-[state=open]:bg-glass-active',
      )}
    >
      <OwnAvatar menu={menu} />
      {compact ? null : (
        <>
          <span className="min-w-0 flex-1 leading-tight">
            <span className="flex min-w-0 items-center gap-1.5">
              <b className="min-w-0 truncate font-semibold">{user.name}</b>
              {state.status ? <StatusEmoji status={state.status} /> : null}
            </span>
            <span className="block truncate text-xs text-fg-subtle">{user.role}</span>
          </span>
          <ChevronDown aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
        </>
      )}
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
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { t: tApp } = useTranslation('app')
  const { theme, setTheme } = useTheme()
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
      <DropdownMenuSub>
        <DropdownMenuSubTrigger icon={<SunMoon aria-hidden />}>
          {tCommon('theme.label')}
        </DropdownMenuSubTrigger>
        <DropdownMenuSubContent className="w-48">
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
        </DropdownMenuSubContent>
      </DropdownMenuSub>
      <DropdownMenuSeparator />
      {menu.onOpenSettings ? (
        <DropdownMenuItem
          icon={<Settings aria-hidden />}
          shortcut={`${modKeyLabel()},`}
          onSelect={menu.onOpenSettings}
        >
          {tCommon('shell.settings')}
        </DropdownMenuItem>
      ) : null}
      {inApp ? (
        <DropdownMenuItem icon={<Server aria-hidden />} onSelect={changeServer}>
          {tApp('menu.servers')}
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

function AccountSheet({
  menu,
  open,
  onOpenChange,
}: {
  menu: AccountMenu
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { t: tApp } = useTranslation('app')
  const { theme, setTheme } = useTheme()
  const line = useStatusLine()
  const [section, setSection] = useState<'pause' | 'theme' | null>(null)
  const { state } = menu
  // Each choice closes the sheet, as a menu item closes its menu.
  const then = (action: () => void) => () => {
    onOpenChange(false)
    action()
  }

  return (
    <PhoneSheet
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (!next) setSection(null)
      }}
      title={t('menu.title')}
    >
      <MenuHeader menu={menu} />
      {state.status ? (
        <>
          <PhoneSheetItem
            icon={<EmojiIcon emoji={state.status.emoji || DEFAULT_STATUS_EMOJI} />}
            end={state.status.expires_at ? line({ ...state.status, text: '' }) : undefined}
            onClick={then(() => menu.setDialog('status'))}
          >
            {state.status.text || t('menu.statusSet')}
          </PhoneSheetItem>
          <PhoneSheetItem icon={<X aria-hidden />} onClick={then(menu.clearStatus)}>
            {t('status.clear')}
          </PhoneSheetItem>
        </>
      ) : (
        <PhoneSheetItem icon={<Smile aria-hidden />} onClick={then(() => menu.setDialog('status'))}>
          {t('menu.updateStatus')}
        </PhoneSheetItem>
      )}
      <PhoneSheetItem
        icon={<DotIcon presence={state.presence === 'active' ? 'away' : 'online'} />}
        onClick={then(menu.toggleAway)}
      >
        {state.presence === 'active' ? t('menu.setAway') : t('menu.setActive')}
      </PhoneSheetItem>
      <PhoneSheetItem
        icon={state.pausedUntil ? <BellOff aria-hidden /> : <Bell aria-hidden />}
        end={state.pausedUntil ? menu.pausedText : undefined}
        expanded={section === 'pause'}
        onClick={() => setSection(section === 'pause' ? null : 'pause')}
      >
        {state.pausedUntil ? t('menu.paused') : t('menu.pause')}
      </PhoneSheetItem>
      {section === 'pause' ? (
        <div className="ml-6 grid">
          {state.pausedUntil ? (
            <PhoneSheetItem icon={<Bell aria-hidden />} onClick={then(menu.resume)}>
              {t('menu.resume')}
            </PhoneSheetItem>
          ) : null}
          {PAUSE_FOR.map((choice) => (
            <PhoneSheetItem key={choice} onClick={then(() => menu.pauseFor(choice))}>
              {t(`menu.pauseFor.${choice}`)}
            </PhoneSheetItem>
          ))}
          <PhoneSheetItem onClick={then(() => menu.setDialog('pause'))}>
            {t('menu.pauseFor.custom')}
          </PhoneSheetItem>
          <PhoneSheetItem onClick={then(menu.openNotificationSettings)}>
            {t('menu.notificationSettings')}
          </PhoneSheetItem>
        </div>
      ) : null}
      <PhoneSheetItem
        icon={<SunMoon aria-hidden />}
        expanded={section === 'theme'}
        onClick={() => setSection(section === 'theme' ? null : 'theme')}
      >
        {tCommon('theme.label')}
      </PhoneSheetItem>
      {section === 'theme' ? (
        <div className="grid gap-3 px-2 py-2">
          <SegmentedControl<ThemePreference>
            label={tCommon('theme.label')}
            value={theme}
            onValueChange={setTheme}
            options={(['light', 'dark', 'system'] as const).map((value) => ({
              value,
              label: tCommon(`theme.${value}`),
            }))}
          />
        </div>
      ) : null}
      <div aria-hidden className={menuSeparatorClasses} />
      {menu.onOpenSettings ? (
        <PhoneSheetItem icon={<Settings aria-hidden />} onClick={then(menu.onOpenSettings)}>
          {tCommon('shell.settings')}
        </PhoneSheetItem>
      ) : null}
      {inApp ? (
        <PhoneSheetItem icon={<Server aria-hidden />} onClick={then(changeServer)}>
          {tApp('menu.servers')}
        </PhoneSheetItem>
      ) : null}
      {menu.onSignOut ? (
        <>
          <div aria-hidden className={menuSeparatorClasses} />
          <PhoneSheetItem icon={<LogOut aria-hidden />} onClick={then(menu.onSignOut)}>
            {tCommon('shell.signOut')}
          </PhoneSheetItem>
        </>
      ) : null}
    </PhoneSheet>
  )
}
