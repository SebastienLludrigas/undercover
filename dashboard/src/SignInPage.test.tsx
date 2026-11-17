import { AuthError, type Session, type User } from "@supabase/supabase-js";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { stubApi, stubSession } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function fillIn(email: string, password: string) {
  fireEvent.change(screen.getByLabelText("Email"), {
    target: { value: email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: password },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

it("sends a handler who isn't signed in to the sign-in page", async () => {
  stubApi();
  stubSession(null);
  renderAt("/scoreboard");
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
  expect(screen.queryByRole("navigation")).toBeNull();
});

it("signs in with an email and password", async () => {
  stubApi();
  const { signIn } = stubSession(null);
  signIn.mockResolvedValue({
    data: { user: {} as User, session: {} as Session },
    error: null,
  });
  renderAt("/sign-in");
  fillIn("dana.whitfield@undercover.example", "secret");
  expect(signIn).toHaveBeenCalledWith({
    email: "dana.whitfield@undercover.example",
    password: "secret",
  });
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeDefined();
});

it("says why a sign-in failed", async () => {
  stubApi();
  const { signIn } = stubSession(null);
  signIn.mockResolvedValue({
    data: { user: null, session: null },
    error: new AuthError("Invalid login credentials", 400),
  });
  renderAt("/sign-in");
  fillIn("dana.whitfield@undercover.example", "wrong");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Invalid login credentials",
  );
});

it("shows who is signed in, and signs out", async () => {
  stubApi();
  const { signOut } = stubSession();
  renderAt("/");
  const header = within(await screen.findByRole("banner"));
  expect(await header.findByText("Dana Whitfield")).toBeDefined();
  fireEvent.click(header.getByRole("button", { name: "Sign out" }));
  expect(signOut).toHaveBeenCalledWith({ scope: "local" });
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
});

it("says why the backend refuses someone signed in, and lets them sign out", async () => {
  const reason = "sam@undercover.example isn't one of our handlers";
  stubApi({
    "/handlers/me": Response.json({ detail: reason }, { status: 401 }),
  });
  const { signOut } = stubSession();
  renderAt("/");
  expect(await screen.findByText(reason)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(signOut).toHaveBeenCalledWith({ scope: "local" });
});

it("sends the access token with each request", async () => {
  const fetch = stubApi();
  renderAt("/");
  await screen.findByText("Dana Whitfield");
  const [, init] = fetch.mock.calls[0];
  expect(new Headers(init?.headers).get("Authorization")).toBe(
    "Bearer dana-token",
  );
});
