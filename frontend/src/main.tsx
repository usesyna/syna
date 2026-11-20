import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/bricolage-grotesque/opsz.css'
import '@fontsource-variable/figtree'
import '@/styles/index.css'
import '@/i18n'
import { App } from '@/app/App'
import { currentFontPair, loadFontPair } from '@/lib/fontPair'

// The pair of the last visit starts loading with the app, not once /instance has answered.
void loadFontPair(currentFontPair())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
