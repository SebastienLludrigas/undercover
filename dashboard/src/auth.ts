import { createClient, type Session } from "@supabase/supabase-js";
import { createContext, use, useEffect, useState } from "react";
import type { Handler } from "./api";

/** The dashboard's one Supabase client, which signs handlers in and out. */
export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
);

/** Sign a handler in with their email address and password; the error carries
 * Supabase's message. */
export async function signIn(email: string, password: string): Promise<void> {
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) throw new Error(error.message);
}

/** Sign the handler out of this browser. */
export async function signOut(): Promise<void> {
  await supabase.auth.signOut({ scope: "local" });
}

/** The signed-in handler's access token, refreshed when it has expired. */
export async function accessToken(): Promise<string | undefined> {
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token;
}

/** The least a sign-in has left when it's handed to the Copilot, which works
 * with it for up to 20 minutes. */
const RENEW_UNDER_S = 20 * 60;

/** The access token, renewed first when it has less than 20 minutes left; when
 * renewing fails, the one there is. */
export async function renewedAccessToken(): Promise<string | undefined> {
  const { data } = await supabase.auth.getSession();
  const { session } = data;
  if (!session) return undefined;
  const left = (session.expires_at ?? 0) - Date.now() / 1000;
  if (left >= RENEW_UNDER_S) return session.access_token;
  const renewed = await supabase.auth.refreshSession();
  return renewed.data.session?.access_token ?? session.access_token;
}

/** The session as it changes: undefined until it is known, null when nobody is
 * signed in. */
export function useSession(): Session | null | undefined {
  const [session, setSession] = useState<Session | null>();
  useEffect(() => {
    const { data } = supabase.auth.onAuthStateChange((_event, changed) => {
      setSession(changed);
    });
    return () => {
      data.subscription.unsubscribe();
    };
  }, []);
  return session;
}

export const HandlerContext = createContext<Handler | null>(null);

/** The signed-in handler, inside the pages a handler sees once signed in. */
export function useHandler(): Handler {
  const handler = use(HandlerContext);
  if (!handler) throw new Error("useHandler is only for signed-in pages");
  return handler;
}
