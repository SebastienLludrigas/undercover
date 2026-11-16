/**
 * A stand-in for Jev, the judge, in the end-to-end tests, on port 8005. It
 * grades every claim 2.4, most likely an A, with the same grounds and not the
 * same section, for $0.00002.
 */
import { createServer } from "node:http";

const ANSWER = {
  answers: {
    grade: {
      type: "score",
      score: 2.4,
      probabilities: { 0: 0.05, 1: 0.1, 2: 0.25, 3: 0.6 },
    },
    same_grounds: { type: "noul", noul: 0.9 },
    same_section: { type: "noul", noul: 0.2 },
  },
  model: "typesafe/jev-1.13",
  usage: { input_tokens: 400, output_tokens: 3, cost: 0.00002 },
};

createServer((request, response) => {
  const path = request.url.split("?")[0];
  if (request.method === "POST" && path === "/api/alpha/decisions") {
    request.resume();
    request.on("end", () => {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify(ANSWER));
    });
    return;
  }
  response.writeHead(request.method === "GET" ? 200 : 404);
  response.end();
}).listen(8005, "127.0.0.1");
