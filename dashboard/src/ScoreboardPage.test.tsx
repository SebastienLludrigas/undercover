import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Evaluation, EvaluationDetail, ScoredClaim } from "./api";
import { App } from "./App";
import { ROUTES, stubApi, posted } from "./fixtures";
import { moment } from "./format";

const EVALUATION: Evaluation = {
  run_id: "eval-1",
  kind: "evaluation",
  n: 5,
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  eval_set: "evaluation",
  tiny: true,
  status: "finished",
  stop_reason: null,
  started_at: "2026-11-10T09:00:00+00:00",
  finished_at: "2026-11-10T09:02:00+00:00",
  cost: 0.1,
  seconds: 120,
  scores: {
    decision_accuracy: 0.4,
    accuracy: 0.2,
    cost_of_mistakes: 1652,
    straight_through: 0.8,
    cost_per_claim: 0.02,
    seconds_per_claim: 30,
    seconds: 120,
    grade: 1.6,
    judge_cost: 0.0004,
  },
};

function scored(claim: Partial<ScoredClaim>): ScoredClaim {
  return {
    claim_id: "CLM-1015-E1",
    copy_of: "CLM-1015",
    status: "decided",
    decision: "decline",
    payout: 0,
    handler_decision: "decline",
    handler_payout: 0,
    right: true,
    mistake_cost: 0,
    started_at: "2026-11-10T09:00:01+00:00",
    seconds: 20,
    cost: 0.02,
    grade: 2,
    letter: "B",
    same_grounds: 0.9,
    same_section: 0.3,
    judge_cost: 0.0001,
    ...claim,
  };
}

const DETAIL: EvaluationDetail = {
  ...EVALUATION,
  claims: [
    scored({}),
    scored({
      claim_id: "CLM-1017-E1",
      copy_of: "CLM-1017",
      decision: "approve",
      payout: 100,
      handler_decision: "refer",
      right: false,
      mistake_cost: 100,
      grade: null,
      letter: null,
      same_grounds: null,
      same_section: null,
      judge_cost: null,
    }),
    scored({
      claim_id: "CLM-1020-E1",
      copy_of: "CLM-1020",
      status: "in_progress",
      decision: null,
      payout: null,
      handler_decision: "approve",
      handler_payout: 240,
      right: false,
      mistake_cost: 50,
      grade: 0,
      letter: "F",
      same_grounds: 0,
      same_section: 0,
      judge_cost: 0,
    }),
  ],
};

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

it("opens the scoreboard from the header", async () => {
  stubApi();
  renderAt("/");
  fireEvent.click(await screen.findByRole("link", { name: "Scoreboard" }));
  expect(
    await screen.findByRole("heading", { name: "Scoreboard" }),
  ).toBeDefined();
  expect(await screen.findByText("No evaluations yet.")).toBeDefined();
});

it("lists each evaluation with its set, N, model, status and measures", async () => {
  stubApi({ ...ROUTES, "/evaluations": [EVALUATION] });
  renderAt("/scoreboard");
  const table = await screen.findByRole("table", { name: "Evaluations" });
  const cells = within(table).getAllByRole("row")[1].querySelectorAll("td");
  expect([...cells].map((cell) => cell.textContent)).toEqual([
    moment(EVALUATION.started_at),
    "Evaluation set, tiny",
    "5",
    "openai/gpt-6-luna low",
    "Finished",
    "40%",
    "20%",
    "1.60",
    "$1,652.00",
    "80%",
    "$0.0200",
    "$0.0004",
    "30s",
    "2m 0s",
  ]);
  expect(within(table).getByRole("link").getAttribute("href")).toBe(
    "/scoreboard/eval-1",
  );
});

it("shows no grade for an evaluation with no graded claims", async () => {
  const ungraded = { ...EVALUATION.scores, grade: null, judge_cost: 0 };
  stubApi({ ...ROUTES, "/evaluations": [{ ...EVALUATION, scores: ungraded }] });
  renderAt("/scoreboard");
  const table = await screen.findByRole("table", { name: "Evaluations" });
  const cells = within(table).getAllByRole("row")[1].querySelectorAll("td");
  expect(cells[7].textContent).toBe("Not graded");
});

it("starts an evaluation of the set the handler picks", async () => {
  const fetch = stubApi({
    ...ROUTES,
    "/evaluations": [],
    "POST /evaluations": { run_id: "eval-2" },
  });
  renderAt("/scoreboard");
  const field = await screen.findByLabelText("Claim agents at once");
  expect(field).toHaveProperty("value", "3");
  fireEvent.change(screen.getByLabelText("Set"), {
    target: { value: "held_out" },
  });
  fireEvent.click(screen.getByLabelText("Only its five tiny claims"));
  fireEvent.change(field, { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Start" }));
  expect(screen.getByRole("button", { name: "Start" })).toHaveProperty(
    "disabled",
    true,
  );
  const post = await posted(fetch);
  expect(post[0]).toBe("/api/evaluations");
  expect(post[1]?.body).toBe(
    JSON.stringify({ n: 5, eval_set: "held_out", tiny: true }),
  );
  await vi.waitFor(() => {
    expect(screen.getByRole("button", { name: "Start" })).toHaveProperty(
      "disabled",
      false,
    );
  });
  expect(screen.getByLabelText("Set")).toHaveProperty("value", "held_out");
  expect(screen.getByLabelText("Only its five tiny claims")).toHaveProperty(
    "checked",
    true,
  );
  expect(field).toHaveProperty("value", "5");
});

it("shows the backend's reason when an evaluation can't start", async () => {
  stubApi({
    ...ROUTES,
    "/evaluations": [],
    "POST /evaluations": Response.json(
      { detail: "A dispatch or evaluation is already running" },
      { status: 409 },
    ),
  });
  renderAt("/scoreboard");
  fireEvent.click(await screen.findByRole("button", { name: "Start" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "A dispatch or evaluation is already running",
  );
});

it("shows an evaluation's measures and marks its misses", async () => {
  stubApi({ ...ROUTES, "/evaluations/eval-1": DETAIL });
  renderAt("/scoreboard/eval-1");
  const measures = await screen.findByRole("list", { name: "Scores" });
  expect(within(measures).getByText("Decision accuracy")).toBeDefined();
  expect(within(measures).getByText("$1,652.00")).toBeDefined();
  expect(within(measures).getByText("Grade")).toBeDefined();
  expect(within(measures).getByText("1.60")).toBeDefined();
  expect(within(measures).getByText("Judge cost")).toBeDefined();
  expect(within(measures).getByText("$0.0004")).toBeDefined();
  const table = screen.getByRole("table", { name: "Claims" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.className)).toEqual(["", "miss", "miss"]);
  expect(rows.map((row) => row.textContent)).toEqual([
    "CLM-1015-E1CLM-1015Declined$0.00Declined$0.00RightB 2.00YesNo$0.00$0.020020s",
    "CLM-1017-E1CLM-1017Referred$0.00Approved$100.00MissNot graded——$100.00$0.020020s",
    "CLM-1020-E1CLM-1020Approved$240.00No decisionMissF 0.00NoNo$50.00$0.020020s",
  ]);
  expect(
    within(table)
      .getByRole("link", { name: "CLM-1017-E1" })
      .getAttribute("href"),
  ).toBe("/claims/CLM-1017-E1");
});

it("shows why an evaluation stopped", async () => {
  const stopped = {
    ...DETAIL,
    status: "stopped" as const,
    stop_reason: "Stopped by Dana Whitfield",
  };
  stubApi({ ...ROUTES, "/evaluations/eval-1": stopped });
  renderAt("/scoreboard/eval-1");
  expect(await screen.findByText("Stopped by Dana Whitfield")).toBeDefined();
});

it("says when an evaluation does not exist", async () => {
  stubApi();
  renderAt("/scoreboard/eval-9");
  expect(
    await screen.findByRole("heading", {
      level: 1,
      name: "Evaluation not found",
    }),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Back to the scoreboard" })
      .getAttribute("href"),
  ).toBe("/scoreboard");
});
