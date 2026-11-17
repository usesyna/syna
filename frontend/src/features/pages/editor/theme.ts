import type { Theme } from '@blocknote/mantine'

/*
 * The editor reads the design tokens through CSS variables, so it follows the
 * light and dark themes of the app without a theme of its own.
 */
export const editorTheme: Theme = {
  colors: {
    editor: { text: 'var(--color-fg)', background: 'var(--color-surface)' },
    menu: { text: 'var(--color-fg)', background: 'var(--color-raised)' },
    tooltip: { text: 'var(--color-fg-inverse)', background: 'var(--color-inverse)' },
    hovered: { text: 'var(--color-fg)', background: 'var(--color-muted)' },
    selected: { text: 'var(--color-secondary-text)', background: 'var(--color-secondary-soft)' },
    disabled: { text: 'var(--color-fg-disabled)', background: 'var(--color-muted)' },
    shadow: 'var(--color-overlay)',
    border: 'var(--color-border-strong)',
    sideMenu: 'var(--color-fg-subtle)',
    highlights: {
      gray: { text: 'var(--color-fg-muted)', background: 'var(--color-muted)' },
      brown: { text: 'var(--identity-3)', background: 'var(--color-warning-soft)' },
      red: { text: 'var(--color-danger-text)', background: 'var(--color-danger-soft)' },
      orange: { text: 'var(--color-accent-text)', background: 'var(--color-accent-soft)' },
      yellow: { text: 'var(--color-warning-text)', background: 'var(--color-warning-soft)' },
      green: { text: 'var(--color-success-text)', background: 'var(--color-success-soft)' },
      blue: { text: 'var(--color-info-text)', background: 'var(--color-info-soft)' },
      purple: { text: 'var(--identity-4)', background: 'var(--color-info-soft)' },
      pink: { text: 'var(--identity-2)', background: 'var(--color-accent-soft)' },
    },
  },
  borderRadius: 6,
  fontFamily: 'var(--font-text)',
}
