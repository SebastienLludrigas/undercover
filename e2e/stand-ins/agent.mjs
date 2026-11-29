/**
 * A stand-in for the agent's AgentCore app in the end-to-end tests, on port
 * 8003. It accepts every payload posted to /invocations, answers /ping as
 * healthy, and lists the payloads it was given at GET /started, oldest first.
 */
import { createServer } from "node:http";

const started = [];

function answer(response, body) {
  response.writeHead(200, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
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
  response.writeHead(404);
  response.end();
}).listen(8003, "127.0.0.1");
