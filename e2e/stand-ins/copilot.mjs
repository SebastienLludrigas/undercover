/**
 * A stand-in for the Copilot's AgentCore app in the end-to-end tests, on port
 * 8007. It accepts every payload posted to /invocations, lists them at GET
 * /started with the handler it checked each one's sign-in as, and plays a
 * scripted turn through the app at UNDERCOVER_API with the payload's sign-in,
 * as the Copilot does:
 *
 * - a message that asks to sign off a claim pauses on that claim, which the app
 *   fills into the card;
 * - the answer sign_off records the sign_off_claim card, signs the claim off
 *   and finishes; cancel finishes with "I haven't signed off ...";
 * - any other message records a lookup, an action, a refusal and a formatted
 *   answer, a second and a half apart, so the cards arrive one by one.
 */
import { createServer } from "node:http";

const API = process.env.UNDERCOVER_API;
const APART_MS = 1500;
const SIGN_OFF = /sign off (CLM-\d{4})/i;

const started = [];

/** The claim each paused conversation waits on. */
const paused = new Map();

function answer(response, body) {
  response.writeHead(200, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The app's operations, called with the handler's sign-in. */
function app(signIn) {
  const call = async (method, path, body) => {
    const response = await fetch(`${API}/api${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${signIn}`,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { ok: response.ok, body: await response.json() };
  };
  return {
    get: (path) => call("GET", path),
    post: (path, body) => call("POST", path, body),
  };
}

/** Record a tool's card on the turn: its call, then its result from the app. */
async function card(on, turnId, { tool, kind, input, args }, run) {
  const callId = `${tool}-${String(turnId)}-${input}`;
  const steps = `/copilot/turns/${String(turnId)}/steps`;
  await on.post(steps, {
    kind: "tool_call",
    content: { call_id: callId, tool, kind, input, args },
  });
  const { ok, body } = await run();
  await on.post(steps, {
    kind: "tool_result",
    content: {
      call_id: callId,
      status: ok ? "done" : "refused",
      content: JSON.stringify(body),
      sources: [],
      seconds: 0.2,
    },
  });
}

const ANSWER = [
  "Here's where things stand: I looked up one claim and started a dispatch, and the claim I checked last isn't in the queue at all.",
  "",
  "- I looked up CLM-1011",
  "- I started a dispatch with 1 claim agent",
  "",
  "| Claim | Status |",
  "| --- | --- |",
  "| CLM-1011 | Waiting |",
].join("\n");

function finish(on, turnId, said) {
  return on.post(`/copilot/turns/${String(turnId)}/finish`, {
    answer: said,
    model_calls: 2,
    cost: 0.0012,
    seconds: 4,
  });
}

/** Look up, start a dispatch, be refused, then answer. */
async function lookAround(on, turnId) {
  const lookup = { tool: "get_claim", kind: "claims", input: "CLM-1011" };
  await card(on, turnId, { ...lookup, args: { claim_id: "CLM-1011" } }, () =>
    on.get("/claims/CLM-1011"),
  );
  await wait(APART_MS);
  const action = { tool: "start_dispatch", kind: "action", input: "1" };
  await card(on, turnId, { ...action, args: { n: 1 } }, () =>
    on.post("/dispatches", { n: 1 }),
  );
  await wait(APART_MS);
  const refused = { tool: "get_claim", kind: "claims", input: "CLM-9999" };
  await card(on, turnId, { ...refused, args: { claim_id: "CLM-9999" } }, () =>
    on.get("/claims/CLM-9999"),
  );
  await wait(APART_MS);
  await finish(on, turnId, ANSWER);
}

async function play(payload) {
  const on = app(payload.sign_in);
  const me = await on.get("/handlers/me");
  started.push({ ...payload, checked_as: me.ok ? me.body.name : null });
  if (!me.ok) return;
  const turnId = payload.turn_id;
  if (payload.operation === "turn") {
    const asked = SIGN_OFF.exec(payload.message);
    if (asked) {
      paused.set(payload.conversation_id, asked[1]);
      await on.post(`/copilot/turns/${String(turnId)}/pause`, {
        claim_id: asked[1],
        seconds: 1,
      });
      return;
    }
    await lookAround(on, turnId);
    return;
  }
  const claimId = paused.get(payload.conversation_id);
  if (payload.answer === "cancel") {
    await finish(
      on,
      turnId,
      `I haven't signed off ${claimId}. What would you like to do instead?`,
    );
    return;
  }
  const signOff = { tool: "sign_off_claim", kind: "action", input: claimId };
  await card(on, turnId, { ...signOff, args: { claim_id: claimId } }, () =>
    on.post(`/claims/${claimId}/sign-off`),
  );
  await finish(on, turnId, `Signed off ${claimId} and paid it.`);
}

createServer((request, response) => {
  const path = request.url.split("?")[0];
  if (request.method === "POST" && path === "/invocations") {
    let body = "";
    request.on("data", (chunk) => {
      body += chunk;
    });
    request.on("end", () => {
      const payload = JSON.parse(body);
      if (payload.operation === "health") {
        answer(response, { healthy: true });
        return;
      }
      answer(response, { accepted: true });
      void play(payload);
    });
    return;
  }
  if (request.method === "GET" && path === "/ping") {
    const now = Math.floor(Date.now() / 1000);
    answer(response, { status: "Healthy", time_of_last_update: now });
    return;
  }
  if (request.method === "GET" && path === "/started") {
    answer(response, started);
    return;
  }
  response.writeHead(404);
  response.end();
}).listen(8007, "127.0.0.1");
