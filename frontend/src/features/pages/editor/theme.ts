import type { Theme } from '@blocknote/mantine'

/*
 * The editor reads the design tokens through CSS variables, so it follows the
 * light and dark themes of the app without a theme of its own. Its menus and
 * toolbars are float glass (editor.css): rows inside them use the glass fills.
 */
export const editorTheme: Theme = {
  textColor: {
    primary: 'var(--color-fg)',
    secondary: 'var(--color-fg-muted)',
    placeholder: 'var(--color-fg-muted)',
    muted: 'var(--color-fg-subtle)',
    menu: 'var(--color-fg)',
    tooltip: 'var(--color-fg-inverse)',
    hovered: 'var(--color-fg)',
    selected: 'var(--color-secondary-text)',
    disabled: 'var(--color-fg-disabled)',
    gray: 'var(--color-fg-muted)',
    brown: 'var(--identity-3)',
    red: 'var(--color-danger-text)',
    orange: 'var(--color-accent-text)',
    yellow: 'var(--color-warning-text)',
    green: 'var(--color-success-text)',
    blue: 'var(--color-info-text)',
    purple: 'var(--identity-4)',
    pink: 'var(--identity-2)',
  },
  backgroundColor: {
    editor: 'var(--color-surface)',
    muted: 'var(--color-muted)',
    menu: 'transparent',
    tooltip: 'var(--color-inverse)',
    hovered: 'var(--glass-fill-hover)',
    selected: 'var(--glass-fill-accent)',
    disabled: 'transparent',
    gray: 'var(--color-muted)',
    brown: 'var(--color-warning-soft)',
    red: 'var(--color-danger-soft)',
    orange: 'var(--color-accent-soft)',
    yellow: 'var(--color-warning-soft)',
    green: 'var(--color-success-soft)',
    blue: 'var(--color-info-soft)',
    purple: 'var(--color-info-soft)',
    pink: 'var(--color-accent-soft)',
  },
  border: { color: 'var(--glass-border)', colorStrong: 'var(--color-border-strong)' },
  focusRing: { color: 'var(--color-focus)' },
  radius: { small: 'var(--radius-md)', medium: 'var(--radius-lg)', large: 'var(--radius-lg)' },
  shadow: { default: 'var(--glass-shadow-2)', subtle: 'var(--shadow-control)' },
  success: { background: 'var(--color-success-soft)', color: 'var(--color-success-text)' },
  warning: { color: 'var(--color-warning-text)' },
  accent: { color: 'var(--color-info-text)' },
  error: { background: 'var(--color-danger-soft)', color: 'var(--color-danger-text)' },
  fontFamily: { default: 'var(--font-text)' },
}
