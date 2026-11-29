/**
 * A stand-in for the agent's AgentCore app in the end-to-end tests, on port
 * 8003. It accepts every payload posted to /invocations and works none of them:
 * the tests play the agent. It answers /ping as healthy, lists the payloads it
 * was given at GET /started, oldest first, and at POST /stop stops each run and
 * round it was given that's still going, through the agent's own operations at
 * UNDERCOVER_API with UNDERCOVER_API_KEY, so no test leaves work behind.
 */
import { createServer } from "node:http";

const API = process.env.UNDERCOVER_API;
const KEY = process.env.UNDERCOVER_API_KEY;
const REASON = { reason: "The test is over" };

const started = [];

function answer(response, body) {
  response.writeHead(200, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
}

/** The agent's operation that stops the work a payload started, if any. */
function stopping(payload) {
  if (payload.operation === "work_run") {
    return `/api/runs/${payload.run_id}/stop`;
  }
  if (["work_round", "carry_round_on"].includes(payload.operation)) {
    return `/api/improver/rounds/${payload.round_id}/stop`;
  }
  return null;
}

/** Stop the work each payload started; work already over is refused or left
 * as it is, which is fine. */
async function stop() {
  const paths = [...new Set(started.map(stopping).filter(Boolean))];
  for (const path of paths) {
    await fetch(`${API}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-API-Key": KEY },
      body: JSON.stringify(REASON),
    });
  }
  return paths;
}

createServer((request, response) => {
  const path = request.url.split("?")[0];
  if (request.method === "POST" && path === "/invocations") {
    let body = "";
    request.on("data", (chunk) => {
      body += chunk;
    });
    request.on("end", () => {
      started.push(JSON.parse(body));
      answer(response, { accepted: true });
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
  if (request.method === "POST" && path === "/stop") {
    stop().then((paths) => answer(response, { stopped: paths }));
    return;
  }
  response.writeHead(404);
  response.end();
}).listen(8003, "127.0.0.1");
