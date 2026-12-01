import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { HandlerContext, supabase } from "./auth";
import { Copilot } from "./Copilot";
import {
  CONVERSATION_ID,
  conversation,
  READ,
  turn,
  WAITING,
} from "./copilotFixtures";
import type { Turn } from "./copilotTypes";
import { DANA, posted, settle, stubApi, stubSession } from "./fixtures";

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const STARTED = { conversation_id: CONVERSATION_ID, turn_id: 1 };

const SECOND = 1000;

const SUGGESTED = [
  "What needs me today?",
  "How did the latest dispatch go?",
  "Are we meeting the success criteria we agreed?",
  "What does the policy wording say about baggage delays?",
];

function showCopilot() {
  render(
    <MemoryRouter>
      <HandlerContext value={DANA}>
        <Copilot />
      </HandlerContext>
    </MemoryRouter>,
  );
  return screen.getByRole("complementary", { name: "Copilot" });
}

function box() {
  return screen.getByLabelText<HTMLTextAreaElement>("Ask the Copilot");
}

/** The API with the conversation as it reads, and a message's start. */
function api(turns: Turn[], more: Record<string, unknown> = {}) {
  return stubApi({
    "/copilot/conversations": [],
    "POST /copilot/conversations": STARTED,
    [READ]: conversation(turns),
    ...more,
  });
}

it("is open on a first visit, collapses to its tab, opens again and remembers", () => {
  api([]);
  showCopilot();
  fireEvent.click(screen.getByRole("button", { name: "Collapse the Copilot" }));
  expect(screen.queryByLabelText("Ask the Copilot")).toBeNull();
  expect(localStorage.getItem("copilot")).toBe("collapsed");
  cleanup();
  showCopilot();
  const tab = screen.getByRole("button", { name: "Open the Copilot" });
  expect(tab.title).toBe("Open the Copilot");
  fireEvent.click(tab);
  expect(box()).toBeDefined();
  expect(localStorage.getItem("copilot")).toBeNull();
});

it("greets the handler by first name with the four questions, and sends one clicked", async () => {
  const fetch = api([turn()]);
  const sidebar = showCopilot();
  expect(
    within(sidebar).getByText("Hello Dana. What can I help you with?"),
  ).toBeDefined();
  const asked = SUGGESTED.map((question) =>
    within(sidebar).getByRole("button", { name: question }),
  );
  expect(asked).toHaveLength(4);
  expect(
    within(sidebar).getByText("Signed in as Dana Whitfield"),
  ).toBeDefined();
  fireEvent.click(asked[0]);
  const [url, init] = await posted(fetch);
  expect(url).toBe("/api/copilot/conversations");
  expect(JSON.parse(init?.body as string)).toEqual({
    message: "What needs me today?",
  });
  expect(await screen.findByText("Nothing waits for you.")).toBeDefined();
});

it("sends with Enter, starts a line with Shift+Enter, and sends the next message in the conversation", async () => {
  const fetch = api([turn()], {
    [`POST ${READ}/turns`]: { ...STARTED, turn_id: 2 },
  });
  showCopilot();
  fireEvent.change(box(), { target: { value: "First?" } });
  fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
  await settle();
  expect(
    fetch.mock.calls.filter(([, init]) => init?.method === "POST"),
  ).toHaveLength(0);
  fireEvent.keyDown(box(), { key: "Enter" });
  await screen.findByText("Nothing waits for you.");
  expect(box().value).toBe("");
  fireEvent.change(box(), { target: { value: "Second?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  await vi.waitFor(() => {
    const urls = fetch.mock.calls
      .filter(([, init]) => init?.method === "POST")
      .map(([url]) => url);
    expect(urls).toEqual(["/api/copilot/conversations", `/api${READ}/turns`]);
  });
});

it("turns the box off while a turn works, and asks for the confirmation first while one waits", async () => {
  api([turn({ status: "working", answer: null })]);
  showCopilot();
  fireEvent.change(box(), { target: { value: "Hello?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  await vi.waitFor(() => {
    expect(box().disabled).toBe(true);
  });
  cleanup();
  api([WAITING]);
  showCopilot();
  fireEvent.change(box(), { target: { value: "Sign off CLM-1013" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  await screen.findByRole("region", { name: "Confirm the sign-off" });
  expect(box().disabled).toBe(true);
  expect(box().placeholder).toBe("Answer the confirmation above first");
});

it("shows why a message wasn't sent", async () => {
  api([], {
    "POST /copilot/conversations": Response.json(
      { detail: "The Copilot isn't running" },
      { status: 503 },
    ),
  });
  showCopilot();
  fireEvent.change(box(), { target: { value: "Hello?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  expect(await screen.findByText("The Copilot isn't running")).toBeDefined();
});

/** The number of times the conversation has been read. */
function reads(fetch: ReturnType<typeof stubApi>): number {
  return fetch.mock.calls.filter(([url]) => url === `/api${READ}`).length;
}

it.each(["done", "failed", "stopped", "waiting"] as const)(
  "reads the conversation every second while its last turn works, and not once it's %s",
  async (status) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const routes = {
      "/copilot/conversations": [],
      "POST /copilot/conversations": STARTED,
      [READ]: conversation([turn({ status: "working", answer: null })]),
    };
    const fetch = stubApi(routes);
    showCopilot();
    fireEvent.change(box(), { target: { value: "Hello?" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await vi.waitFor(() => {
      expect(reads(fetch)).toBe(1);
    });
    await act(() => vi.advanceTimersByTimeAsync(SECOND));
    expect(reads(fetch)).toBe(2);
    routes[READ] = conversation([
      turn({ status, answer: null, confirmation: WAITING.confirmation }),
    ]);
    await act(() => vi.advanceTimersByTimeAsync(SECOND));
    expect(reads(fetch)).toBe(3);
    await act(() => vi.advanceTimersByTimeAsync(SECOND * 3));
    expect(reads(fetch)).toBe(3);
  },
);

it("lists the earlier conversations newest first, opens one, and starts a new one", async () => {
  api([turn()], {
    "/copilot/conversations": [
      {
        conversation_id: CONVERSATION_ID,
        title: "What's on my plate?",
        started_at: "2026-12-01T10:00:00+00:00",
      },
      {
        conversation_id: "older",
        title: "How did the latest dispatch go?",
        started_at: "2026-11-30T09:00:00+00:00",
      },
    ],
  });
  const sidebar = showCopilot();
  const earlier = await within(sidebar).findByText("Earlier conversations");
  const list = earlier.closest("details") as HTMLElement;
  expect(
    within(list)
      .getAllByRole("button", { hidden: true })
      .map((b) => b.textContent),
  ).toEqual(["What's on my plate?", "How did the latest dispatch go?"]);
  fireEvent.click(
    within(list).getByRole("button", {
      name: "What's on my plate?",
      hidden: true,
    }),
  );
  expect(
    await within(sidebar).findByText("Nothing waits for you."),
  ).toBeDefined();
  fireEvent.click(
    within(sidebar).getByRole("button", { name: "New conversation" }),
  );
  expect(
    within(sidebar).getByText("Hello Dana. What can I help you with?"),
  ).toBeDefined();
});

/** The token the latest write carried. */
function bearer(init: RequestInit | undefined): string {
  return (init?.headers as Record<string, string>).Authorization;
}

it("renews the sign-in before sending when it has less than 20 minutes left", async () => {
  stubSession("dana-token", 10 * 60);
  const refresh = vi.spyOn(supabase.auth, "refreshSession").mockResolvedValue({
    data: { session: { access_token: "renewed-token" }, user: null },
    error: null,
  } as never);
  const fetch = api([turn()]);
  showCopilot();
  fireEvent.change(box(), { target: { value: "Hello?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  const [, init] = await posted(fetch);
  expect(refresh).toHaveBeenCalledOnce();
  expect(bearer(init)).toBe("Bearer renewed-token");
});

it("sends with the session there is when it has 20 minutes or more left", async () => {
  const refresh = vi.spyOn(supabase.auth, "refreshSession");
  const fetch = api([turn()]);
  showCopilot();
  fireEvent.change(box(), { target: { value: "Hello?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  const [, init] = await posted(fetch);
  expect(refresh).not.toHaveBeenCalled();
  expect(bearer(init)).toBe("Bearer dana-token");
});

it("sends with the session there is when renewing fails", async () => {
  stubSession("dana-token", 60);
  vi.spyOn(supabase.auth, "refreshSession").mockResolvedValue({
    data: { session: null, user: null },
    error: new Error("Network down"),
  } as never);
  const fetch = api([turn()]);
  showCopilot();
  fireEvent.change(box(), { target: { value: "Hello?" } });
  fireEvent.keyDown(box(), { key: "Enter" });
  const [, init] = await posted(fetch);
  expect(bearer(init)).toBe("Bearer dana-token");
});
