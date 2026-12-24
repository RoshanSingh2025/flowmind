"use client";

import * as React from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";

type ToastType = "default" | "success" | "error" | "info" | "destructive";

export const TOAST_TIMEOUT = 4500;

export interface ToastInput {
  title: string;
  description?: string;
  variant?: ToastType;
  type?: ToastType;
}

export interface ToastItem {
  id: string;
  title: string;
  description?: string;
  type: ToastType;
  timestamp: number;
}

interface ToastContextValue {
  toasts: ToastItem[];
  addToast: (title: string, description?: string, type?: ToastType) => () => void;
  dismissToast: (id: string) => void;
  toast: (input: ToastInput) => () => void;
}

const ToastContext = React.createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = React.useState<ToastItem[]>([]);
  const timersRef = React.useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());

  React.useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
    };
  }, []);

  const dismissToast = React.useCallback((id: string) => {
    const existing = timersRef.current.get(id);
    if (existing) {
      clearTimeout(existing);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const addToast = React.useCallback(
    (title: string, description?: string, type: ToastType = "default") => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
      const now = Date.now();
      setToasts((prev) => [...prev.slice(-4), { id, title, description, type, timestamp: now }]);

      const timer = setTimeout(() => {
        timersRef.current.delete(id);
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, TOAST_TIMEOUT);
      timersRef.current.set(id, timer);

      return () => dismissToast(id);
    },
    [dismissToast]
  );

  const toast = React.useCallback(
    ({ title, description, variant, type }: ToastInput) => {
      return addToast(title, description, variant ?? type ?? "default");
    },
    [addToast]
  );

  const value = React.useMemo(
    () => ({ toasts, addToast, dismissToast, toast }),
    [toasts, addToast, dismissToast, toast]
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        aria-atomic="false"
        className="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-full max-w-sm flex-col gap-2 px-4 sm:px-0"
      >
        {toasts.map((item) => {
          const isError = item.type === "destructive" || item.type === "error";
          const isSuccess = item.type === "success";
          const styleClass = isError
            ? "border-red-500/35 bg-[#191114]/95 text-red-200"
            : isSuccess
              ? "border-emerald-500/35 bg-[#0f1916]/95 text-emerald-200"
              : "border-white/15 bg-[#0d1017]/95 text-foreground";
          const Icon = isError ? AlertTriangle : isSuccess ? CheckCircle2 : Info;

          return (
            <div
              key={item.id}
              role={isError ? "alert" : "status"}
              className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border p-3.5 shadow-2xl backdrop-blur-md ${styleClass}`}
            >
              <Icon className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium leading-tight">{item.title}</p>
                {item.description && (
                  <p className="mt-1 text-xs leading-relaxed opacity-85">{item.description}</p>
                )}
              </div>
              <button
                type="button"
                aria-label="Dismiss notification"
                onClick={() => dismissToast(item.id)}
                className="rounded p-0.5 opacity-60 transition-opacity hover:opacity-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = React.useContext(ToastContext);
  const [localToasts, setLocalToasts] = React.useState<ToastItem[]>([]);

  const fallbackAddToast = React.useCallback(
    (title: string, description?: string, type: ToastType = "default") => {
      const id = Math.random().toString(36).slice(2, 11);
      const now = Date.now();
      setLocalToasts((prev) => [...prev, { id, title, description, type, timestamp: now }]);
      const timer = setTimeout(() => {
        setLocalToasts((prev) => prev.filter((t) => t.id !== id));
      }, TOAST_TIMEOUT);
      return () => clearTimeout(timer);
    },
    []
  );

  const fallbackToast = React.useCallback(
    ({ title, description, variant, type }: ToastInput) => {
      return fallbackAddToast(title, description, variant ?? type ?? "default");
    },
    [fallbackAddToast]
  );

  if (ctx) {
    return ctx;
  }
  return {
    toasts: localToasts,
    addToast: fallbackAddToast,
    dismissToast: (id: string) => setLocalToasts((prev) => prev.filter((t) => t.id !== id)),
    toast: fallbackToast,
  };
}

export function Toast({ title, description, type = "default" }: ToastInput) {
  const { addToast } = useToast();

  React.useEffect(() => {
    return addToast(title, description, type);
  }, [addToast, title, description, type]);

  return null;
}
