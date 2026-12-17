import { Activity, Columns3, Combine, FileStack, Handshake, History, KeyRound, LayoutDashboard, MapPin, Scale, Settings, ShieldCheck, TrendingUp, Users, Workflow } from 'lucide-react'
import { hasPermission, isStaffRole } from '@/config/roles'

const allowedTo = (permission) => (user) => hasPermission(user, permission)

/** A partner's staff (scope "partner", src/config/partners.js): only Partner requests. */
export const isPartnerStaff = (user) => user?.scope === 'partner'

/** Who can open the report on settlements; the server lists the same. */
export const SETTLEMENT_READERS = ['cases.work', 'obligations.verify', 'cases.decide', 'cases.disburse', 'reports.team']

/**
 * Sidebar sections. An item is shown when `allow(user)` is true; the server enforces
 * the same permissions on every request, so hiding an item is convenience, not security.
 */
export const NAV_SECTIONS = [
  {
    label: 'Work',
    items: [
      { to: '/admin', label: 'Dashboard', icon: LayoutDashboard, end: true, allow: (user) => isStaffRole(user.role) && !isPartnerStaff(user) },
      { to: '/admin/applications', label: 'Applications', icon: FileStack, allow: (user) => isStaffRole(user.role) && !isPartnerStaff(user) },
      { to: '/admin/partner-requests', label: 'Partner requests', icon: Handshake, allow: allowedTo('partner.confirm') },
      { to: '/admin/pipeline', label: 'Pipeline', icon: Columns3, allow: allowedTo('pipeline.view') },
      // Only where the server settles loans with loans (Shell passes what it found).
      { to: '/admin/settlements', label: 'Settlements', icon: Combine, needs: 'settlements', allow: (user) => !isPartnerStaff(user) && SETTLEMENT_READERS.some((permission) => hasPermission(user, permission)) },
    ],
  },
  {
    label: 'Policy',
    items: [
      { to: '/admin/rules', label: 'Policy rules', icon: Scale, allow: (user) => hasPermission(user, 'rules.view') || hasPermission(user, 'rules.manage') },
      { to: '/admin/workflow', label: 'Workflow', icon: Workflow, allow: allowedTo('settings.manage') },
    ],
  },
  {
    label: 'People',
    items: [
      { to: '/admin/users', label: 'Team', icon: Users, allow: allowedTo('users.view') },
      { to: '/admin/branches', label: 'Branches', icon: MapPin, allow: (user) => user.role === 'admin' },
      { to: '/admin/agents', label: 'Agents', icon: TrendingUp, allow: allowedTo('reports.team') },
      { to: '/admin/roles', label: 'Roles', icon: KeyRound, allow: allowedTo('roles.manage') },
    ],
  },
  {
    label: 'Oversight',
    items: [
      { to: '/admin/audit', label: 'Audit log', icon: History, allow: allowedTo('audit.view') },
      { to: '/admin/data-requests', label: 'Data requests', icon: ShieldCheck, allow: allowedTo('privacy.manage') },
      { to: '/admin/health', label: 'System health', icon: Activity, allow: allowedTo('system.health') },
      { to: '/admin/settings', label: 'Settings', icon: Settings, allow: allowedTo('settings.manage') },
    ],
  },
]

/** `has`: what this server offers beyond the ordinary pages, by an item's `needs`. */
export const navFor = (user, has = {}) =>
  NAV_SECTIONS.map((section) => ({ ...section, items: section.items.filter((item) => (!item.needs || has[item.needs]) && item.allow(user)) })).filter(
    (section) => section.items.length
  )
