// First: in the native app it changes where requests go.
import '@/lib/server'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/bricolage-grotesque/opsz.css'
import '@fontsource-variable/figtree'
import '@/styles/index.css'
import { i18nReady } from '@/i18n'
import { App } from '@/app/App'
import { createQueryClient } from '@/app/providers'
import { router } from '@/app/router'
import { preloadInitialQueries } from '@/app/initialQueries'
import { currentFontPair, loadFontPair } from '@/lib/fontPair'

// The pair of the last visit starts loading with the app, not once /instance has answered.
void loadFontPair(currentFontPair())

// Fetch startup data while the route and language chunks load.
const queryClient = createQueryClient()
preloadInitialQueries(
  queryClient,
  router.state.location.pathname,
  router.state.matches.some(({ route }) => route.id === 'signed-in'),
)

void i18nReady.then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App queryClient={queryClient} />
    </StrictMode>,
  ),
)
