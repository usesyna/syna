/**
 * Opens the print dialog of the browser, which also saves as PDF, with the page alone on
 * light paper (the print rules are in `styles/print.css`).
 */
export function printPage() {
  const root = document.documentElement
  const { theme } = root.dataset
  root.dataset.theme = 'light'
  // Closed toggles are printed closed, as the reader sees them.
  window.addEventListener(
    'afterprint',
    () => {
      if (theme === undefined) delete root.dataset.theme
      else root.dataset.theme = theme
    },
    { once: true },
  )
  window.print()
}
