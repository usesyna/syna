import {
  ArrowRight,
  Ellipsis,
  History,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  SquareArrowOutUpRight,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useProjects } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button, IconButton } from '@/components/ui/Button'
import type { ButtonProps } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import type { Connection } from './api'
import { abilities } from './health'
import { useConnectorName } from './parts'
import { connectionPath } from './scope'
import { useConnectionOps } from './useOps'
import type { Op } from './useOps'

/** The one thing most worth doing now, if any. */
export function primaryOp(connection: Connection): Op | 'setup' | null {
  const can = abilities(connection)
  if (can.continueSetup) return 'setup'
  if (can.retry) return 'retry'
  if (can.resume) return 'resume'
  return null
}

interface ConnectionActionsProps {
  connection: Connection
  /** Shows the "open" item: on rows, not on the page of the connection. */
  showOpen?: boolean
  /** Shows "Sync now" as a button beside the menu. */
  showSync?: boolean
  size?: ButtonProps['size']
  className?: string
  /** On the main action, for rows that place it apart from the menu. */
  primaryClassName?: string
  menuClassName?: string
}

/** Sync, full resync, pause, resume and retry, from a row or from a connection's page. */
export function ConnectionActions({
  connection,
  showOpen = true,
  showSync = false,
  size = 'sm',
  className,
  primaryClassName,
  menuClassName,
}: ConnectionActionsProps) {
  const { t } = useTranslation('sources')
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data ?? []
  const ops = useConnectionOps()
  const [confirmFull, setConfirmFull] = useState(false)
  const can = abilities(connection)
  const primary = primaryOp(connection)
  const pendingOp =
    ops.pending?.connection.id === connection.id && !ops.pending.undo ? ops.pending.op : undefined
  const connectorName = useConnectorName()(connection.connector, connection.connector_name)

  const primaryButton =
    primary === 'setup' ? (
      <Button
        size={size}
        className={primaryClassName}
        onClick={() =>
          void navigate(connectionPath(workspace.slug, connection, projects, { draft: true }))
        }
      >
        {t('ops.continueSetup')}
        <ArrowRight aria-hidden />
      </Button>
    ) : primary ? (
      <Button
        size={size}
        className={primaryClassName}
        loading={pendingOp === primary}
        onClick={() => ops.run(connection, primary)}
      >
        {primary === 'retry' ? <RotateCcw aria-hidden /> : <Play aria-hidden />}
        {t(`ops.${primary}`)}
      </Button>
    ) : showSync && can.sync ? (
      <Button
        size={size}
        className={primaryClassName}
        loading={pendingOp === 'sync'}
        onClick={() => ops.run(connection, 'sync')}
      >
        <RefreshCw aria-hidden />
        {t('ops.sync')}
      </Button>
    ) : null

  const hasMenu = can.sync || can.pause || can.resume || can.retry || showOpen
  return (
    <div className={cn('flex items-center gap-1.5', className)}>
      {primaryButton}
      {hasMenu ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton
              size={size}
              className={menuClassName}
              label={t('ops.more', { name: connection.name })}
              icon={<Ellipsis aria-hidden />}
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {can.sync ? (
              <DropdownMenuItem
                icon={<RefreshCw aria-hidden />}
                shortcut={showOpen ? undefined : 's'}
                onSelect={() => ops.run(connection, 'sync')}
              >
                {t('ops.sync')}
              </DropdownMenuItem>
            ) : null}
            {can.sync ? (
              <DropdownMenuItem
                icon={<History aria-hidden />}
                onSelect={() => setConfirmFull(true)}
              >
                {t('ops.full')}
              </DropdownMenuItem>
            ) : null}
            {can.retry && primary !== 'retry' ? (
              <DropdownMenuItem
                icon={<RotateCcw aria-hidden />}
                onSelect={() => ops.run(connection, 'retry')}
              >
                {t('ops.retry')}
              </DropdownMenuItem>
            ) : null}
            {can.pause ? (
              <DropdownMenuItem
                icon={<Pause aria-hidden />}
                shortcut={showOpen ? undefined : 'p'}
                onSelect={() => ops.run(connection, 'pause')}
              >
                {t('ops.pause')}
              </DropdownMenuItem>
            ) : null}
            {can.resume && primary !== 'resume' ? (
              <DropdownMenuItem
                icon={<Play aria-hidden />}
                onSelect={() => ops.run(connection, 'resume')}
              >
                {t('ops.resume')}
              </DropdownMenuItem>
            ) : null}
            {showOpen ? (
              <DropdownMenuItem
                icon={<SquareArrowOutUpRight aria-hidden />}
                onSelect={() => void navigate(connectionPath(workspace.slug, connection, projects))}
              >
                {t('ops.open')}
              </DropdownMenuItem>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      <ConfirmDialog
        open={confirmFull}
        onOpenChange={setConfirmFull}
        title={t('full.title')}
        confirmLabel={t('full.confirm')}
        onConfirm={() => {
          setConfirmFull(false)
          ops.run(connection, 'full')
        }}
      >
        <p>{t('full.body', { source: connectorName })}</p>
        <p>{t('full.when')}</p>
      </ConfirmDialog>
    </div>
  )
}
