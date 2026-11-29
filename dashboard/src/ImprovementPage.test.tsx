import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Round } from "./api";
import { App } from "./App";
import {
  CHANGE_PROPOSAL,
  later,
  MARCUS,
  posted,
  RECIPE_1,
  RECIPE_2,
  ROUND,
  ROUNDS,
  ROUTES,
  settle,
  stubApi,
  VERSION_1,
  VERSION_2,
} from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderImprovement(
  rounds: Round[],
  routes: Record<string, unknown> = {},
) {
  const fetch = stubApi({ ...ROUTES, "/rounds": rounds, ...routes });
  render(
    <MemoryRouter initialEntries={["/improvement"]}>
      <App />
    </MemoryRouter>,
  );
  return fetch;
}

it("shows the page once its rounds have come too, so that nothing below them moves", async () => {
  const rounds = later();
  renderImprovement([], { "/rounds": rounds.response });
  await settle();
  expect(screen.queryByRole("table", { name: "Recipe versions" })).toBeNull();
  rounds.answer([ROUND]);
  expect(
    await screen.findByRole("table", { name: "Recipe versions" }),
  ).toBeDefined();
});

async function roundPanel() {
  return within(await screen.findByRole("region", { name: "Round 1" }));
}

function currentStep() {
  const steps = screen.getByRole("list", {
    name: "Where the round has got to",
  });
  return within(steps)
    .getAllByRole("listitem")
    .find((step) => step.getAttribute("aria-current") === "step");
}

it("shows the first evaluations as they start", async () => {
  renderImprovement([ROUNDS.firstEvaluations]);
  const panel = await roundPanel();
  expect(currentStep()?.textContent).toBe("First evaluations2 of 3");
  expect(
    panel.getByText(
      "Running the current version's first evaluations: 2 of 3 started.",
    ),
  ).toBeDefined();
});

it("shows the improver working", async () => {
  renderImprovement([ROUNDS.improving]);
  const panel = await roundPanel();
  expect(currentStep()?.textContent).toBe("Change");
  expect(panel.getByText("The improver is working on a change.")).toBeDefined();
});

it("shows a change waiting with its diff, and the model and effort before and after", async () => {
  renderImprovement([ROUNDS.changeWaiting]);
  const proposal = within(
    await screen.findByRole("region", { name: "Proposed change" }),
  );
  expect(proposal.getByText("Check the dates.").tagName).toBe("INS");
  const effort = proposal.getByText("Reasoning effort").parentElement;
  expect(effort?.querySelector("del")?.textContent).toBe("low");
  expect(effort?.querySelector("ins")?.textContent).toBe("medium");
  expect(proposal.getByText(VERSION_2.reason)).toBeDefined();
  expect(
    (await roundPanel()).getByText("A change waits for a handler's approval."),
  ).toBeDefined();
});

it("approves a change once the handler confirms it", async () => {
  const fetch = renderImprovement([ROUNDS.changeWaiting], {
    "POST /rounds/round-1/proposals/1/decision": { round_id: "round-1" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByText("Approve this change?")).toBeDefined();
  fireEvent.click(dialog.getByRole("button", { name: "Approve" }));
  const [path, init] = await posted(fetch);
  expect(path).toBe("/api/rounds/round-1/proposals/1/decision");
  expect(JSON.parse(init?.body as string)).toEqual({
    decision: "approve",
    reason: "",
  });
});

it("rejects a change with the handler's reason", async () => {
  const fetch = renderImprovement([ROUNDS.changeWaiting], {
    "POST /rounds/round-1/proposals/1/decision": { round_id: "round-1" },
  });
  const reject = await screen.findByRole("button", { name: "Reject" });
  expect(reject).toHaveProperty("disabled", true);
  fireEvent.change(screen.getByLabelText("Reason for rejecting"), {
    target: { value: "Too vague." },
  });
  fireEvent.click(reject);
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByText("Reject this change?")).toBeDefined();
  fireEvent.click(dialog.getByRole("button", { name: "Reject" }));
  const [, init] = await posted(fetch);
  expect(JSON.parse(init?.body as string)).toEqual({
    decision: "reject",
    reason: "Too vague.",
  });
});

it("shows a refused decision with the backend's reason", async () => {
  renderImprovement([ROUNDS.changeWaiting], {
    "POST /rounds/round-1/proposals/1/decision": Response.json(
      { detail: "A dispatch is running" },
      { status: 409 },
    ),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Approve" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "A dispatch is running",
  );
});

it("shows the evaluations of the version being tried", async () => {
  renderImprovement([ROUNDS.evaluating]);
  const panel = await roundPanel();
  expect(currentStep()?.textContent).toBe("Evaluations1 of 3");
  expect(
    panel.getByText("Evaluating version 2: 1 of 3 started."),
  ).toBeDefined();
});

it("shows the verdict with the held-out scores before and after", async () => {
  renderImprovement([ROUNDS.verdict]);
  const verdict = within(
    await screen.findByRole("region", { name: "Verdict" }),
  );
  expect(verdict.getByText("Version 2 kept: accuracy improved.")).toBeDefined();
  const accuracy = verdict.getByRole("row", { name: /Accuracy/ });
  expect(accuracy.textContent).toContain("64%");
  expect(accuracy.textContent).toContain("80%");
  expect(verdict.getByRole("row", { name: /Grade/ }).textContent).toContain(
    "2.10",
  );
});

it("shows a recipe waiting with its diff", async () => {
  renderImprovement([ROUNDS.recipeWaiting]);
  const proposal = within(
    await screen.findByRole("region", { name: "Proposed recipe" }),
  );
  expect(proposal.getByText("2. Propose a change.").tagName).toBe("DEL");
  expect(proposal.getByText("2. Propose one rule at a time.").tagName).toBe(
    "INS",
  );
  await roundPanel();
  expect(currentStep()?.textContent).toBe("Recipe");
});

it("shows a finished round with its verdict, and offers a new round", async () => {
  renderImprovement([ROUNDS.finished]);
  const panel = await roundPanel();
  expect(panel.getByText("Finished.")).toBeDefined();
  expect(panel.getByRole("region", { name: "Verdict" })).toBeDefined();
  expect(
    panel.queryByRole("list", { name: "Where the round has got to" }),
  ).toBeNull();
  expect(screen.getByRole("button", { name: "Start a round" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "Stop the round" })).toBeNull();
});

it("shows a stopped round", async () => {
  renderImprovement([ROUNDS.stopped]);
  const panel = await roundPanel();
  expect(panel.getByText("Stopped by Dana Whitfield")).toBeDefined();
  expect(screen.getByRole("button", { name: "Start a round" })).toBeDefined();
});

it("shows why a round the agent's work left stopped", async () => {
  const stopped = {
    ...ROUNDS.stopped,
    stopped_by: null,
    stop_reason: "The agent stopped answering",
  };
  renderImprovement([stopped]);
  const panel = await roundPanel();
  expect(panel.getByText("The agent stopped answering")).toBeDefined();
});

it("offers no decision on a proposal its stopped round left waiting", async () => {
  renderImprovement([{ ...ROUNDS.stopped, proposals: [CHANGE_PROPOSAL] }]);
  const panel = await roundPanel();
  expect(panel.getByText("Stopped by Dana Whitfield")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

it("lists the round's proposals with who decided them and why", async () => {
  const rejected = {
    ...CHANGE_PROPOSAL,
    status: "rejected",
    decided_by: "Dana Whitfield",
    decided_at: "2026-11-16T10:10:00+00:00",
    rejection: "Too vague.",
  } as const;
  renderImprovement([{ ...ROUNDS.improving, proposals: [rejected] }]);
  const table = within(await screen.findByRole("table", { name: "Proposals" }));
  const row = table.getByRole("row", { name: /Rejected/ });
  expect(row.textContent).toContain("Change");
  expect(row.textContent).toContain(CHANGE_PROPOSAL.reason);
  expect(row.textContent).toContain("Dana Whitfield");
  expect(row.textContent).toContain("Too vague.");
});

it("starts a round once the handler confirms it", async () => {
  const fetch = renderImprovement([], {
    "POST /rounds": { round_id: "round-1" },
  });
  expect(await screen.findByText("No round has run yet.")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Start a round" }));
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Start the round" }));
  const [path] = await posted(fetch);
  expect(path).toBe("/api/rounds");
});

it("stops an open round once the handler confirms it", async () => {
  const fetch = renderImprovement([ROUND], {
    "POST /rounds/round-1/stop": ROUNDS.stopped,
  });
  const stop = await screen.findByRole("button", { name: "Stop the round" });
  expect(screen.queryByRole("button", { name: "Start a round" })).toBeNull();
  fireEvent.click(stop);
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByText("Stop round 1?")).toBeDefined();
  fireEvent.click(dialog.getByRole("button", { name: "Stop the round" }));
  const [path] = await posted(fetch);
  expect(path).toBe("/api/rounds/round-1/stop");
});

it("lists the rounds, newest first, with the scores, verdict and cost", async () => {
  const second = { ...ROUND, round_no: 2, round_id: "round-2" };
  renderImprovement([second, ROUNDS.finished]);
  const table = within(await screen.findByRole("table", { name: "Rounds" }));
  const [, newest, oldest] = table.getAllByRole("row");
  expect(newest.textContent).toContain("First evaluations");
  expect(oldest.textContent).toContain("Finished");
  expect(oldest.textContent).toContain("64% → 80%");
  expect(oldest.textContent).toContain("1.80 → 2.10");
  expect(oldest.textContent).toContain("Kept");
  expect(oldest.textContent).toContain("accuracy improved");
  expect(oldest.textContent).toContain("$0.1234");
});

it("charts the held-out accuracy and grade of each version", async () => {
  renderImprovement([ROUNDS.finished], {
    "/configuration": [{ ...VERSION_2, current: true }, VERSION_1],
  });
  const accuracy = await screen.findByRole("img", {
    name: "Held-out accuracy of each version",
  });
  const points = [...accuracy.querySelectorAll("circle title")].map(
    (title) => title.textContent,
  );
  expect(points).toEqual(["Version 1: 64%", "Version 2: 68%"]);
  const grade = screen.getByRole("img", {
    name: "Held-out grade of each version",
  });
  expect(grade.querySelector("circle title")?.textContent).toBe(
    "Version 1: 1.80",
  );
});

it("lists the recipe's versions with what each changed", async () => {
  renderImprovement([], { "/recipes": [RECIPE_2, RECIPE_1] });
  const table = within(
    await screen.findByRole("table", { name: "Recipe versions" }),
  );
  fireEvent.click(
    table.getByRole("button", { name: "What changed in recipe version 2" }),
  );
  const change = within(
    await screen.findByRole("region", { name: "Recipe version 2" }),
  );
  expect(change.getByText("2. Propose one rule at a time.").tagName).toBe(
    "INS",
  );
});

it("tells a handler who can't approve over the limit what they can't do and why", async () => {
  renderImprovement([ROUNDS.changeWaiting], { "/handlers/me": MARCUS });
  expect(
    await screen.findByText(
      "Marcus Oyelaran can't start or stop a round, or approve or reject a proposal: only a handler who can sign off payouts over the limit can.",
    ),
  ).toBeDefined();
  expect(await screen.findByRole("button", { name: "Approve" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.getByLabelText("Reason for rejecting")).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.getByRole("button", { name: "Stop the round" })).toHaveProperty(
    "disabled",
    true,
  );
});
