import type { Page } from '../types'

export const pages: Record<Page, { title: string; description: string; icon: string }> = {
  overview: { title: 'Overview', description: 'A clear view of your API workspace.', icon: 'grid' },
  keys: {
    title: 'API keys',
    description: 'Create, manage, and revoke your access credentials.',
    icon: 'key',
  },
  plans: {
    title: 'Plans & limits',
    description: 'Find the right capacity for your integrations.',
    icon: 'layers',
  },
  routes: {
    title: 'API routes',
    description: 'Connect services and shape the requests between them.',
    icon: 'route',
  },
}
export function currentPage(admin: boolean): Page {
  const value = window.location.hash.slice(1) as Page
  return Object.hasOwn(pages, value) && (value !== 'routes' || admin) ? value : 'overview'
}
