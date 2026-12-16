"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { ApiError, dtmApi } from "@/lib/api-client";
import type { UserProfile } from "@/lib/types";

type ThemeMode = "dark" | "light";
type ToastVariant = "success" | "error" | "info";

interface ToastItem {
  id: string;
  title: string;
  description?: string;
  variant: ToastVariant;
}

interface AuthContextValue {
  user: UserProfile | null;
  loading: boolean;
  refreshUser: () => Promise<UserProfile | null>;
  setAuthenticatedUser: (user: UserProfile | null) => void;
  logout: () => Promise<void>;
}

interface ThemeContextValue {
  theme: ThemeMode;
  toggleTheme: () => void;
  setTheme: (mode: ThemeMode) => void;
}

interface ToastContextValue {
  showToast: (title: string, variant?: ToastVariant, description?: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const ThemeContext = createContext<ThemeContextValue | null>(null);
const ToastContext = createContext<ToastContextValue | null>(null);

const PUBLIC_AUTH_PATHS = new Set(["/login", "/register"]);

export function AppProviders({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();

  const [theme, setThemeState] = useState<ThemeMode>("dark");
  const [user, setUser] = useState<UserProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  useEffect(() => {
    const saved = window.localStorage.getItem("dtm_theme");
    const initial: ThemeMode = saved === "light" ? "light" : "dark";
    setThemeState(initial);
    document.documentElement.classList.toggle("dark", initial === "dark");
  }, []);

  const setTheme = useCallback((mode: ThemeMode) => {
    setThemeState(mode);
    window.localStorage.setItem("dtm_theme", mode);
    document.documentElement.classList.toggle("dark", mode === "dark");
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme(theme === "dark" ? "light" : "dark");
  }, [theme, setTheme]);

  const showToast = useCallback(
    (title: string, variant: ToastVariant = "info", description?: string) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev.slice(-3), { id, title, description, variant }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((item) => item.id !== id));
      }, 4500);
    },
    []
  );

  const refreshUser = useCallback(async (): Promise<UserProfile | null> => {
    try {
      const profile = await dtmApi.getMe();
      setUser(profile);
      return profile;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setUser(null);
        return null;
      }
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  useEffect(() => {
    if (loading) return;
    const isPublic = PUBLIC_AUTH_PATHS.has(pathname);
    if (!user && !isPublic) {
      router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`);
    } else if (user && isPublic) {
      router.replace("/");
    }
  }, [loading, user, pathname, router]);

  const logout = useCallback(async () => {
    try {
      await dtmApi.logout();
    } finally {
      setUser(null);
      showToast("Signed out", "info", "Your session has been invalidated.");
      router.replace("/login");
    }
  }, [router, showToast]);

  const authValue = useMemo(
    () => ({
      user,
      loading,
      refreshUser,
      setAuthenticatedUser: setUser,
      logout,
    }),
    [user, loading, refreshUser, logout]
  );

  const themeValue = useMemo(
    () => ({ theme, toggleTheme, setTheme }),
    [theme, toggleTheme, setTheme]
  );

  const toastValue = useMemo(() => ({ showToast }), [showToast]);

  return (
    <ThemeContext.Provider value={themeValue}>
      <ToastContext.Provider value={toastValue}>
        <AuthContext.Provider value={authValue}>
          {children}
          <div
            aria-live="polite"
            className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2 px-4 sm:px-0"
          >
            {toasts.map((toast) => (
              <div
                key={toast.id}
                className={`pointer-events-auto flex items-start gap-3 rounded-xl border p-3.5 shadow-lg backdrop-blur transition-all ${
                  toast.variant === "success"
                    ? "border-emerald-500/40 bg-slate-900/95 text-emerald-100"
                    : toast.variant === "error"
                      ? "border-rose-500/40 bg-slate-900/95 text-rose-100"
                      : "border-sky-500/40 bg-slate-900/95 text-slate-100"
                }`}
              >
                {toast.variant === "success" && (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                )}
                {toast.variant === "error" && (
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                )}
                {toast.variant === "info" && (
                  <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium">{toast.title}</div>
                  {toast.description && (
                    <div className="mt-0.5 text-xs text-slate-300">{toast.description}</div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setToasts((prev) => prev.filter((item) => item.id !== toast.id))}
                  aria-label="Dismiss notification"
                  className="text-slate-400 hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            ))}
          </div>
        </AuthContext.Provider>
      </ToastContext.Provider>
    </ThemeContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AppProviders");
  return ctx;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used inside AppProviders");
  return ctx;
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used inside AppProviders");
  return ctx;
}
