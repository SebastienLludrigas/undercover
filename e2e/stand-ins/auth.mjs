/**
 * A stand-in for Supabase Auth in the end-to-end tests, on port 8004. It signs
 * handlers' tokens with a key of its own, serves its public key, signs in any
 * handler with the password "stand-in-password" and answers the cross-origin
 * checks of the end-to-end tests' dashboard.
 */
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";

const PASSWORD = "stand-in-password";
const DASHBOARD = "http://localhost:5174";
const handlers = JSON.parse(readFileSync("data/handlers.json", "utf8"));
const { privateKey, publicKey } = generateKeyPairSync("ec", {
  namedCurve: "P-256",
});
const jwk = publicKey.export({ format: "jwk" });
const kid = createHash("sha256").update(JSON.stringify(jwk)).digest("hex");

const encode = (value) =>
  Buffer.from(JSON.stringify(value)).toString("base64url");

/** An ES256 access token for a handler, as Supabase Auth issues. */
function token(user, expiresAt) {
  const header = encode({ alg: "ES256", typ: "JWT", kid });
  const claims = encode({
    sub: user.id,
    email: user.email,
    aud: "authenticated",
    role: "authenticated",
    iat: Math.floor(Date.now() / 1000),
    exp: expiresAt,
  });
  const signature = sign("sha256", Buffer.from(`${header}.${claims}`), {
    key: privateKey,
    dsaEncoding: "ieee-p1363",
  }).toString("base64url");
  return `${header}.${claims}.${signature}`;
}

/** Supabase's answer to a sign-in with a password, or why it failed. */
function signIn({ email, password }) {
  const handler = handlers.find((found) => found.email === email);
  if (!handler || password !== PASSWORD) {
    return [
      400,
      { error_code: "invalid_credentials", msg: "Invalid login credentials" },
    ];
  }
  const expiresAt = Math.floor(Date.now() / 1000) + 3600;
  const user = {
    id: handler.handler_id,
    aud: "authenticated",
    role: "authenticated",
    email,
    app_metadata: {},
    user_metadata: {},
    created_at: "2026-11-01T00:00:00Z",
  };
  return [
    200,
    {
      access_token: token(user, expiresAt),
      token_type: "bearer",
      expires_in: 3600,
      expires_at: expiresAt,
      refresh_token: `refresh-${handler.handler_id}`,
      user,
    },
  ];
}

function answer(request, body) {
  const [path] = (request.url ?? "/").split("?");
  if (path === "/auth/v1/.well-known/jwks.json") {
    return [200, { keys: [{ ...jwk, kid, alg: "ES256", use: "sig" }] }];
  }
  if (path === "/auth/v1/token" && request.method === "POST") {
    return signIn(JSON.parse(body));
  }
  return [404, { msg: "Not found" }];
}

createServer((request, response) => {
  const cors = {
    "Access-Control-Allow-Origin": DASHBOARD,
    "Access-Control-Allow-Headers": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  };
  if (request.method === "OPTIONS") {
    response.writeHead(204, cors).end();
    return;
  }
  let body = "";
  request.on("data", (chunk) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    const [status, json] = answer(request, body);
    response
      .writeHead(status, { ...cors, "Content-Type": "application/json" })
      .end(JSON.stringify(json));
  });
}).listen(8004, "127.0.0.1");
