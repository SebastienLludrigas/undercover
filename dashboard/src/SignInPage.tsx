import { startTransition, useActionState, type SubmitEvent } from "react";
import { failure } from "./api";
import { signIn } from "./auth";

/** The sign-in form: a handler's email address and password. There's no sign-up. */
export function SignInPage() {
  const [error, send, sending] = useActionState<
    string | null,
    () => Promise<unknown>
  >(failure, null);

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = form.get("email") as string;
    const password = form.get("password") as string;
    startTransition(() => {
      send(() => signIn(email, password));
    });
  };

  return (
    <main className="sign-in">
      <section className="panel">
        <p className="brand">UnderCover</p>
        <h1>Sign in</h1>
        <p className="muted">
          Sign in with your UnderCover email address to work the claims queue.
        </p>
        <form onSubmit={submit}>
          <label htmlFor="email">Email</label>
          <input
            id="email"
            name="email"
            type="email"
            autoComplete="username"
            required
          />
          <label htmlFor="password">Password</label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
          />
          <button type="submit" disabled={sending}>
            Sign in
          </button>
          {error && !sending && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
        </form>
      </section>
    </main>
  );
}
