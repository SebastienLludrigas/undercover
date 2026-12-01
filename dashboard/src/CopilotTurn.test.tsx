import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { CARD, called, result, turn, WAITING } from "./copilotFixtures";
import type { Turn } from "./copilotTypes";
import { CopilotTurn } from "./CopilotTurn";
import { posted, stubApi } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** The turn's first card. */
function firstCard(): HTMLDetailsElement {
  const card = document.querySelector<HTMLDetailsElement>(".copilot-card");
  if (!card) throw new Error("No card");
  return card;
}

/** Ten seconds after the cards' calls were asked for. */
const NOW = Date.parse("2026-12-01T10:00:10+00:00");

function show(shown: Turn, onAnswered = vi.fn()) {
  render(
    <MemoryRouter>
      <Routes>
        <Route
          path="/"
          element={
            <CopilotTurn turn={shown} now={NOW} onAnswered={onAnswered} />
          }
        />
        <Route path="/claims/:claimId" element={<p>The claim's page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  return onAnswered;
}

const ANSWER = [
  "Here's what needs you:",
  "",
  "- CLM-1013 waits for your sign-off",
  "- `CLM-1012` was sent back",
  "",
  "| Claim | Payout |",
  "| --- | --- |",
  "| CLM-1013 | $1,350.00 |",
].join("\n");

it("shows the message on the right and the answer as markdown with its small print", () => {
  show(turn({ answer: ANSWER }));
  expect(screen.getByText("What's on my plate?").className).toBe("said");
  const answer = document.querySelector(".copilot-answer");
  expect(answer?.querySelectorAll("li")).toHaveLength(2);
  const table = within(answer as HTMLElement).getByRole("table");
  expect(within(table).getAllByRole("row")).toHaveLength(2);
  expect(screen.getAllByRole("link", { name: "CLM-1013" })).toHaveLength(2);
  expect(screen.getByText("CLM-1012").tagName).toBe("CODE");
  const small = document.querySelector(".small-print");
  expect(small?.textContent).toBe("2 model calls, $0.0042, 3 seconds");
  expect(screen.getByText("$0.0042").className).toBe("mono");
});

it("opens a claim id's page through the router", () => {
  show(turn({ answer: "See CLM-1013." }));
  const link = screen.getByRole("link", { name: "CLM-1013" });
  expect(link.className).toBe("mono");
  fireEvent.click(link);
  expect(screen.getByText("The claim's page")).toBeDefined();
});

it("leaves an id already in a link alone, and opens other links in a new tab", () => {
  show(turn({ answer: "[the claim CLM-1013](https://example.com/claims)" }));
  const link = screen.getByRole("link", { name: "the claim CLM-1013" });
  expect(link.getAttribute("href")).toBe("https://example.com/claims");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(link.className).toBe("");
  expect(screen.getAllByRole("link")).toHaveLength(1);
});

it("says 1 model call and 1 second in the singular", () => {
  show(turn({ model_calls: 1, seconds: 1.2, cost: 0.001 }));
  expect(document.querySelector(".small-print")?.textContent).toBe(
    "1 model call, $0.0010, 1 second",
  );
});

const KINDS = [
  ["claims", "get_claim", "CLM-1012"],
  ["customers", "find_customers", "Price"],
  ["context", "read_section", "4.2"],
  ["work", "wait_for_work", "run-7"],
  ["memory", "search_memory", "What's on my plate?"],
  ["action", "start_dispatch", "3"],
] as const;

it("shows a card for each kind with its icon, tool and main input", () => {
  const steps = KINDS.flatMap(([kind, tool, input], at) => [
    called({ call_id: `call-${String(at)}`, kind, tool, input }),
    result({ call_id: `call-${String(at)}` }),
  ]);
  show(turn({ steps }));
  const cards = document.querySelectorAll(".copilot-card");
  expect(cards).toHaveLength(6);
  for (const [at, [, tool, input]] of KINDS.entries()) {
    const card = cards[at] as HTMLElement;
    expect(card.querySelector("svg.icon")).not.toBeNull();
    expect(within(card).getByText(tool)).toBeDefined();
    expect(within(card).getByText(input)).toBeDefined();
    expect(within(card).getByText("Done in 0.4 s")).toBeDefined();
  }
  expect(cards[5].className).toBe("copilot-card action");
  expect(cards[0].className).toBe("copilot-card");
});

it("shows a card still working with a spinner and its seconds, and the working indicator", () => {
  show(turn({ status: "working", answer: null, steps: [called()] }));
  const card = firstCard();
  expect(within(card).getByText("Working, 10.0 s")).toBeDefined();
  expect(card.querySelector(".spinner")).not.toBeNull();
  expect(document.querySelector(".working")).not.toBeNull();
});

it("never counts a working card's seconds below 0", () => {
  const ahead = called();
  ahead.created_at = "2026-12-01T10:00:20+00:00";
  show(turn({ status: "working", answer: null, steps: [ahead] }));
  expect(screen.getByText("Working, 0.0 s")).toBeDefined();
});

it("shows a refused card with the app's reason", () => {
  const refusal = JSON.stringify({ detail: "Claim CLM-9999 not found" });
  show(
    turn({
      steps: [called(), result({ status: "refused", content: refusal })],
    }),
  );
  expect(screen.getByText("Refused: Claim CLM-9999 not found")).toBeDefined();
});

it.each([
  [
    "stopped",
    "Stopped with its turn",
    "This turn stopped before it finished. Please ask again.",
  ],
  [
    "failed",
    "Failed with its turn",
    "The Copilot couldn't finish: The model is unavailable",
  ],
] as const)(
  "shows a card with no result %s with its turn, and the turn's message",
  (status, cardState, message) => {
    show(
      turn({
        status,
        answer: null,
        error: "The model is unavailable",
        steps: [called()],
      }),
    );
    expect(screen.getByText(cardState)).toBeDefined();
    expect(screen.getByText(message)).toBeDefined();
    expect(document.querySelector(".working")).toBeNull();
  },
);

it("opens a card to what was asked, what came back and the files", () => {
  const source = {
    file: "policy_wording.md",
    system: "Policy library",
    owner: "Legal",
    reviewed: "2026-10-01",
  };
  show(
    turn({
      steps: [
        called({
          tool: "read_section",
          kind: "context",
          args: { section: "4.2" },
        }),
        result({ content: '{"text": "Delayed baggage"}', sources: [source] }),
      ],
    }),
  );
  const card = firstCard();
  expect(card.open).toBe(false);
  fireEvent.click(within(card).getByText("read_section"));
  expect(card.open).toBe(true);
  expect(within(card).getByText(/"section": "4.2"/)).toBeDefined();
  expect(within(card).getByText(/"text": "Delayed baggage"/)).toBeDefined();
  expect(card.querySelector(".card-sources")?.textContent).toBe(
    "policy_wording.md, kept by Legal",
  );
});

it("shows the confirmation card with its facts and both answers while the turn waits", async () => {
  const fetch = stubApi({
    "POST /copilot/turns/2/answer": {
      turn_id: 2,
      answer: "sign_off",
      changed: false,
    },
  });
  const onAnswered = show(WAITING);
  const card = screen.getByRole("region", { name: "Confirm the sign-off" });
  expect(within(card).getByRole("link", { name: "CLM-1013" })).toBeDefined();
  expect(within(card).getByText("Stuart Price")).toBeDefined();
  expect(within(card).getByText("$1,350.00").className).toBe(
    "mono confirmation-payout",
  );
  expect(within(card).getByText("Sign off this payout?")).toBeDefined();
  expect(card.className).toBe("confirmation");
  expect(within(card).getByText(CARD.reason)).toBeDefined();
  expect(document.querySelector(".working")).toBeNull();
  fireEvent.click(
    within(card).getByRole("button", { name: "Sign off and pay" }),
  );
  const [url, init] = await posted(fetch);
  expect(url).toBe("/api/copilot/turns/2/answer");
  expect(JSON.parse(init?.body as string)).toEqual({ answer: "sign_off" });
  await vi.waitFor(() => {
    expect(onAnswered).toHaveBeenCalledOnce();
  });
});

it("sends Cancel as the card's own turn's answer", async () => {
  const fetch = stubApi({
    "POST /copilot/turns/2/answer": {
      turn_id: 2,
      answer: "cancel",
      changed: false,
    },
  });
  show(WAITING);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  const [, init] = await posted(fetch);
  expect(JSON.parse(init?.body as string)).toEqual({ answer: "cancel" });
});

it("shows why the Copilot didn't take an answer, under the card still waiting", async () => {
  stubApi({
    "POST /copilot/turns/2/answer": Response.json(
      { detail: "The Copilot isn't running" },
      { status: 503 },
    ),
  });
  const onAnswered = show(WAITING);
  fireEvent.click(screen.getByRole("button", { name: "Sign off and pay" }));
  expect(await screen.findByText("The Copilot isn't running")).toBeDefined();
  expect(onAnswered).toHaveBeenCalledOnce();
});

const signOffCalled = called({
  call_id: "sign-1",
  tool: "sign_off_claim",
  kind: "action",
  input: "CLM-1013",
});

it.each([
  [
    "an accepted answer alone",
    { status: "working", confirmation_answer: "sign_off", steps: [] },
    "You chose to sign off and pay",
  ],
  [
    "a sign-off card working",
    {
      status: "working",
      confirmation_answer: "sign_off",
      steps: [signOffCalled],
    },
    "Signing off",
  ],
  [
    "a sign-off card done",
    {
      confirmation_answer: "sign_off",
      steps: [signOffCalled, result({ call_id: "sign-1" })],
    },
    "Signed off and paid",
  ],
  [
    "a refused sign-off",
    {
      confirmation_answer: "sign_off",
      steps: [
        signOffCalled,
        result({
          call_id: "sign-1",
          status: "refused",
          content: JSON.stringify({
            detail: "Claim CLM-1013 is decided, not waiting_for_sign_off",
          }),
        }),
      ],
    },
    "Claim CLM-1013 is decided, not waiting_for_sign_off",
  ],
  ["a Cancel", { confirmation_answer: "cancel" }, "Canceled"],
  [
    "a Cancel because the claim changed",
    {
      confirmation_answer: "cancel",
      canceled_because: "The claim changed since the card was shown",
    },
    "Canceled: the claim changed since the card was shown",
  ],
  [
    "a sign-off card cut off by its turn",
    {
      status: "failed",
      confirmation_answer: "sign_off",
      steps: [signOffCalled],
    },
    "The sign-off didn't finish. The claim's page shows where it stands.",
  ],
] as const)(
  "shows %s as its own outcome, on an answered card",
  (_, changes, said) => {
    show({
      ...WAITING,
      status: "done",
      ...changes,
      steps: "steps" in changes ? [...changes.steps] : [],
    });
    const card = screen.getByRole("region", { name: "Confirm the sign-off" });
    expect(card.querySelector(".confirmation-outcome")?.textContent).toBe(said);
    expect(card.className).toBe("confirmation answered");
    expect(within(card).getByText("Payout sign-off")).toBeDefined();
    expect(within(card).queryByText("Sign off this payout?")).toBeNull();
    expect(within(card).queryByRole("button")).toBeNull();
    const paid = said === "Signed off and paid" ? 1 : 0;
    expect(screen.queryAllByText("Signed off and paid")).toHaveLength(paid);
  },
);

/** What the turn shows, top to bottom: each card's input, the confirmation
 * card and the working indicator. */
function shownInOrder(): string[] {
  const shown = document.querySelectorAll(
    ".copilot-card, .confirmation, .working",
  );
  return [...shown].map((element) => {
    if (element.classList.contains("copilot-card")) {
      return element.querySelector(".card-input")?.textContent ?? "";
    }
    return element.classList.contains("working") ? "working" : "confirmation";
  });
}

it("shows the cards that came after the answer below the confirmation card", () => {
  const before = [called(), result()];
  show({
    ...WAITING,
    status: "working",
    confirmation: { ...CARD, after_step: before[1].step_id },
    confirmation_answer: "sign_off",
    steps: [
      ...before,
      called({ ...signOffCalled.content, call_id: "sign-2" }),
      called({ call_id: "after-1", input: "CLM-1011" }),
    ],
  });
  expect(shownInOrder()).toEqual([
    "CLM-1012",
    "confirmation",
    "CLM-1013",
    "CLM-1011",
    "working",
  ]);
});

it("shows every card above a card still waiting or canceled", () => {
  const before = [called(), result()];
  const confirmation = { ...CARD, after_step: before[1].step_id };
  show({ ...WAITING, confirmation, steps: before });
  expect(shownInOrder()).toEqual(["CLM-1012", "confirmation"]);
  cleanup();
  show({
    ...WAITING,
    status: "done",
    confirmation,
    confirmation_answer: "cancel",
    steps: before,
  });
  expect(shownInOrder()).toEqual(["CLM-1012", "confirmation"]);
});

it("reads the outcome from the sign-off after the pause, never from one refused before it", () => {
  const refusedBefore = [
    called({
      call_id: "sign-0",
      tool: "sign_off_claim",
      kind: "action",
      input: "CLM-1012",
    }),
    result({
      call_id: "sign-0",
      status: "refused",
      content: JSON.stringify({
        detail: "Claim CLM-1012 is decided, not waiting_for_sign_off",
      }),
    }),
  ];
  const after = called({ ...signOffCalled.content, call_id: "sign-3" });
  show({
    ...WAITING,
    status: "done",
    confirmation: { ...CARD, after_step: refusedBefore[1].step_id },
    confirmation_answer: "sign_off",
    steps: [...refusedBefore, after, result({ call_id: "sign-3" })],
  });
  const card = screen.getByRole("region", { name: "Confirm the sign-off" });
  expect(card.querySelector(".confirmation-outcome")?.textContent).toBe(
    "Signed off and paid",
  );
  expect(shownInOrder()).toEqual(["CLM-1012", "confirmation", "CLM-1013"]);
});
