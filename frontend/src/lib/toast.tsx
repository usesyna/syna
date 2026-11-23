import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Toast, ToastProvider, ToastViewport } from '@/components/ui/Toast'

interface ToastMessage {
  id: number
  tone: 'success' | 'error'
  title: string
  description?: string
  /** A way back, such as Undo. */
  action?: { label: string; onClick: () => void }
  onDismiss?: () => void
}

type Notify = (message: Omit<ToastMessage, 'id' | 'tone'> & { tone?: ToastMessage['tone'] }) => void

const ToastContext = createContext<Notify>(() => {})

/** What a toast with a way back needs: its id, to take it away when that way is used elsewhere. */
interface Handle {
  show: (message: Parameters<Notify>[0]) => number
  dismiss: (id: number) => void
}
const HandleContext = createContext<Handle>({ show: () => 0, dismiss: () => {} })

let nextId = 1

/** Hosts the toasts of the app. `useToast()` shows one. */
export function Toaster({ children }: { children: ReactNode }) {
  const [messages, setMessages] = useState<ToastMessage[]>([])

  const show = useCallback((message: Parameters<Notify>[0]) => {
    const id = nextId++
    setMessages((current) => [...current, { tone: 'success', ...message, id }])
    return id
  }, [])
  const dismiss = useCallback((id: number) => {
    setMessages((current) => current.filter((item) => item.id !== id))
  }, [])

  const notify = useCallback<Notify>((message) => void show(message), [show])
  const handle = useMemo(() => ({ show, dismiss }), [show, dismiss])

  return (
    <ToastContext.Provider value={notify}>
      <HandleContext.Provider value={handle}>
        <ToastProvider>
          {children}
          {messages.map((message) => (
            <Toast
              key={message.id}
              tone={message.tone}
              title={message.title}
              description={message.description}
              action={message.action}
              onOpenChange={(open) => {
                if (!open) {
                  message.onDismiss?.()
                  dismiss(message.id)
                }
              }}
            />
          ))}
          <ToastViewport />
        </ToastProvider>
      </HandleContext.Provider>
    </ToastContext.Provider>
  )
}

/** Confirms something that already happened, such as "Token revoked". */
export function useToast(): Notify {
  return useContext(ToastContext)
}

/** Like `useToast()`, with the id of the toast and a way to take it away. */
export function useToastHandle(): Handle {
  return useContext(HandleContext)
}
