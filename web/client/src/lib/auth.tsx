import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createContext, useContext, useState, type ReactNode } from 'react';
import { api, tokenStore, type Me } from './api';

interface AuthState {
  me: Me | null;
  loading: boolean;
  /** With a personal API key, or (local demo only) by user id. */
  signIn: (how: { apiKey: string } | { userId: string }) => Promise<void>;
  signOut: () => void;
  can: (action: string) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [token, setToken] = useState(tokenStore.get);
  const { data: me, isLoading } = useQuery({
    queryKey: ['me', token],
    queryFn: api.me,
    enabled: Boolean(token),
    retry: false,
  });

  const value: AuthState = {
    me: me ?? null,
    loading: isLoading,
    async signIn(how) {
      const { token, user } = await ('apiKey' in how ? api.login(how.apiKey) : api.devLogin(how.userId));
      tokenStore.set(token);
      qc.clear();
      qc.setQueryData(['me', token], user);
      setToken(token);
    },
    signOut() {
      tokenStore.clear();
      qc.clear();
      window.location.assign('/login');
    },
    can: (action) => Boolean(me?.actions.includes(action)),
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth outside AuthProvider');
  return ctx;
}
