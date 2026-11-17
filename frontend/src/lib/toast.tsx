import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Toast, ToastProvider, ToastViewport } from '@/components/ui/Toast'

interface ToastMessage {
  id: number
  tone: 'success' | 'error'
  title: string
  description?: string
}

type Notify = (message: Omit<ToastMessage, 'id' | 'tone'> & { tone?: ToastMessage['tone'] }) => void

const ToastContext = createContext<Notify>(() => {})

let nextId = 1

/** Hosts the toasts of the app. `useToast()` shows one. */
export function Toaster({ children }: { children: ReactNode }) {
  const [messages, setMessages] = useState<ToastMessage[]>([])

  const notify = useCallback<Notify>((message) => {
    setMessages((current) => [...current, { tone: 'success', ...message, id: nextId++ }])
  }, [])

  const value = useMemo(() => notify, [notify])

  return (
    <ToastContext.Provider value={value}>
      <ToastProvider>
        {children}
        {messages.map((message) => (
          <Toast
            key={message.id}
            tone={message.tone}
            title={message.title}
            description={message.description}
            onOpenChange={(open) => {
              if (!open) setMessages((current) => current.filter((item) => item.id !== message.id))
            }}
          />
        ))}
        <ToastViewport />
      </ToastProvider>
    </ToastContext.Provider>
  )
}

/** Confirms something that already happened, such as "Token revoked". */
export function useToast(): Notify {
  return useContext(ToastContext)
}
