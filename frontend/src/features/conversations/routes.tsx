import type { FeatureRoutes } from '@/app/featureRoutes'

// The conversation draws the thread itself: the child routes only name it.
function Nothing() {
  return null
}

export default {
  shell: [
    {
      path: '/messages/:conversationId?',
      lazy: async () => ({ Component: (await import('./global/MessagesPage')).MessagesPage }),
    },
  ],
  workspace: [
    {
      path: 'c',
      lazy: async () => ({ Component: (await import('./pages/HomePage')).HomePage }),
    },
    {
      path: 'c/unread',
      lazy: async () => ({ Component: (await import('./pages/ListPages')).UnreadPage }),
    },
    {
      path: 'c/threads',
      lazy: async () => ({ Component: (await import('./pages/ListPages')).ThreadsPage }),
    },
    {
      path: 'c/scheduled',
      lazy: async () => ({
        Component: (await import('./scheduled/ScheduledPage')).ScheduledPage,
      }),
    },
    {
      path: 'c/saved',
      lazy: async () => ({ Component: (await import('./pages/ListPages')).SavedPage }),
    },
    {
      // The thread is a child, so that opening it keeps the conversation as it is.
      path: 'c/:conversationId',
      lazy: async () => ({
        Component: (await import('./view/ConversationPage')).ConversationPage,
      }),
      children: [
        { index: true, Component: Nothing },
        { path: 't/:messageId', Component: Nothing },
      ],
    },
  ],
} satisfies FeatureRoutes
