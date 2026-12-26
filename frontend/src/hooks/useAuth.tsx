import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, setUnauthorizedHandler, tokenStore } from "../api/client";
import type { User } from "../api/types";

interface AuthState {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  /** Start without signing in. */
  visit: () => Promise<void>;
  logout: () => void;
  /** Save changes to the user's own profile. */
  updateProfile: (changes: { display_name?: string; avatar?: string | null }) => Promise<void>;
  /** Why the last Google sign-in failed (shown on the login page). */
  loginError: string | null;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [loginError, setLoginError] = useState<string | null>(null);

  const logout = useCallback(() => {
    tokenStore.clear();
    setUser(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    // Back from Google: ?login_code=... (or ?login_error=...) on the app's URL.
    const params = new URLSearchParams(window.location.search);
    const code = params.get("login_code");
    const error = params.get("login_error");
    if (code || error) {
      window.history.replaceState(null, "", window.location.pathname + window.location.hash);
    }
    if (error) setLoginError(error);
    if (code) {
      api
        .googleExchange(code)
        .then((res) => {
          tokenStore.set(res.access_token);
          setUser(res.user);
        })
        .catch((err) => setLoginError(err instanceof Error ? err.message : "Sign-in failed"))
        .finally(() => setLoading(false));
      return;
    }
    if (!tokenStore.get()) {
      setLoading(false);
      return;
    }
    api
      .me()
      .then(setUser)
      .catch(() => tokenStore.clear())
      .finally(() => setLoading(false));
  }, [logout]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api.login(email, password);
    tokenStore.set(res.access_token);
    setUser(res.user);
  }, []);

  const visit = useCallback(async () => {
    const res = await api.visitor();
    tokenStore.set(res.access_token);
    setUser(res.user);
  }, []);

  const updateProfile = useCallback(async (changes: { display_name?: string; avatar?: string | null }) => setUser(await api.updateMe(changes)), []);

  return <AuthContext value={{ user, loading, login, visit, logout, updateProfile, loginError }}>{children}</AuthContext>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
