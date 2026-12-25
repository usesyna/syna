import {
  Activity,
  Bell,
  Bot,
  FolderClosed,
  Globe,
  History,
  Layers,
  LogIn,
  MessageCircle,
  Palette,
  Plug,
  Settings,
  ShieldCheck,
  Sparkles,
  UserRound,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { PageId } from '../lines/registry'

const ICONS: Record<PageId, LucideIcon> = {
  'you.profile': UserRound,
  'you.notifications': Bell,
  'you.security': ShieldCheck,
  'you.tokens': Plug,
  'ws.general': Settings,
  'ws.people': Users,
  'ws.models': Sparkles,
  'ws.calls': MessageCircle,
  'ws.sharing': Globe,
  'ws.activity': History,
  'server.users': LogIn,
  'server.agents': Bot,
  'server.appearance': Palette,
  'server.sources': Layers,
  'server.status': Activity,
  'project.project': FolderClosed,
}

/** The icon of a page of Settings. */
export function PageIcon({ page, className }: { page: PageId; className?: string }) {
  const Icon = ICONS[page]
  return <Icon aria-hidden className={className} />
}
