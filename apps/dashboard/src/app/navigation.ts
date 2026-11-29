import {
  Activity,
  Cpu,
  LayoutDashboard,
  ListChecks,
  Plug,
  ScrollText,
  Settings,
  ShieldAlert,
  Siren,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  readonly to: string
  readonly label: string
  readonly icon: LucideIcon
  /** Only active on an exact path match (used for the index route). */
  readonly end: boolean
}

export interface NavigationSection {
  readonly title: string
  readonly items: readonly NavigationItem[]
}

/** Primary navigation. Every entry corresponds to a route in `routes.tsx`. */
export const navigation: readonly NavigationSection[] = [
  {
    title: 'Monitor',
    items: [
      { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
      { to: '/devices', label: 'Devices', icon: Cpu, end: false },
      { to: '/events', label: 'Events', icon: Activity, end: false },
      { to: '/findings', label: 'Findings', icon: Siren, end: false },
      { to: '/incidents', label: 'Incidents', icon: ShieldAlert, end: false },
    ],
  },
  {
    title: 'Configure',
    items: [
      { to: '/rules', label: 'Rules', icon: ListChecks, end: false },
      { to: '/integrations', label: 'Integrations', icon: Plug, end: false },
      { to: '/settings', label: 'Settings', icon: Settings, end: false },
    ],
  },
  {
    title: 'Administer',
    items: [{ to: '/audit-log', label: 'Audit log', icon: ScrollText, end: false }],
  },
]

/** The navigation entry (and its section) matching `pathname`, if any. */
export function findNavigationEntry(
  pathname: string,
): { readonly section: NavigationSection; readonly item: NavigationItem } | null {
  for (const section of navigation) {
    for (const item of section.items) {
      const matches = item.end
        ? pathname === item.to
        : pathname === item.to || pathname.startsWith(`${item.to}/`)
      if (matches) {
        return { section, item }
      }
    }
  }
  return null
}
