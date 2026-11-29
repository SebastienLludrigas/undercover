import { Fragment } from "react";
import type { Step } from "./api";
import { Pending } from "./components";
import { listing } from "./format";
import type { Resource } from "./useResource";

interface ToolCall {
  name: string;
  args: Record<string, unknown>;
}

interface ToolResult {
  name: string;
  content: string;
}

/** A file of the context layer, with where it comes from. */
export interface Source {
  file: string;
  system: string;
  owner: string;
  reviewed: string;
}

/** A lookup in the context layer: what was looked up and the files it came from. */
export interface Lookup {
  tool: string;
  what: string;
  sources: Source[];
}

interface MemorySearch {
  query: string;
  found: string[];
}

/** A senior handler's send back: their note and who they are. */
interface SentBack {
  note: string;
  by: string;
}

interface Refusal {
  tool: string;
  reason: string;
  gateway: boolean;
}

const time = new Intl.DateTimeFormat("en-US", { timeStyle: "medium" });

/** Pretty-print the backend's JSON, or show the text as it is. */
function pretty(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function show(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** The app's `detail` on a refusal: a sentence, or the request's errors. */
type Detail = string | { msg: string }[];

/** A refusal's reason in words: the app's `detail`, each of the request's errors
 * by its message, or else the text as it is. */
function because(reason: string): string {
  try {
    const { detail } = JSON.parse(reason) as { detail?: Detail };
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map(({ msg }) => msg).join(" ");
    return reason;
  } catch {
    return reason;
  }
}

function LookupStep({ lookup }: Readonly<{ lookup: Lookup }>) {
  const files = lookup.sources.map(({ file, system }) => `${file} (${system})`);
  return (
    <>
      <p>Looked up {lookup.what}</p>
      <p className="step-detail">From {listing(files)}</p>
    </>
  );
}

function MemorySearchStep({ search }: Readonly<{ search: MemorySearch }>) {
  return (
    <>
      <p>Searched memory for "{search.query}"</p>
      {search.found.length === 0 ? (
        <p className="step-detail">Nothing remembered.</p>
      ) : (
        <ul className="remembered">
          {search.found.map((memory) => (
            <li key={memory}>{memory}</li>
          ))}
        </ul>
      )}
    </>
  );
}

/** A refused tool call, in the alert color, labeled as the Gateway's when it was. */
function RefusalStep({ refusal }: Readonly<{ refusal: Refusal }>) {
  return (
    <>
      <p>
        <strong className="step-flagged">
          {refusal.gateway ? "Refused by the Gateway" : "Refused"}
        </strong>{" "}
        <span className="mono">{refusal.tool}</span>
      </p>
      <p>{because(refusal.reason)}</p>
    </>
  );
}

/** The security check's step, in the alert color when it found an instruction. */
function Screening({ line }: Readonly<{ line: string }>) {
  const flagged = line.startsWith("Instructions found.");
  return (
    <p className={flagged ? "step-flagged" : undefined}>
      <strong>Security check</strong> {line}
    </p>
  );
}

function StepBody({ step }: Readonly<{ step: Step }>) {
  if (step.kind === "screening") {
    return <Screening line={step.content} />;
  }
  if (step.kind === "message") {
    return <p className="step-message">{step.content}</p>;
  }
  if (step.kind === "error") {
    return <p className="step-error">Failed: {step.content}</p>;
  }
  if (step.kind === "lookup") {
    return <LookupStep lookup={JSON.parse(step.content) as Lookup} />;
  }
  if (step.kind === "memory_search") {
    const search = JSON.parse(step.content) as MemorySearch;
    return <MemorySearchStep search={search} />;
  }
  if (step.kind === "memory_save") {
    return (
      <details>
        <summary>Saved to memory: the claim and the decision</summary>
        <pre>{pretty(step.content)}</pre>
      </details>
    );
  }
  if (step.kind === "sent_back") {
    const said = JSON.parse(step.content) as SentBack;
    return (
      <>
        <p>
          <strong>Sent back by {said.by}</strong>
        </p>
        <blockquote className="note">{said.note}</blockquote>
      </>
    );
  }
  if (step.kind === "refusal") {
    return <RefusalStep refusal={JSON.parse(step.content) as Refusal} />;
  }
  if (step.kind === "tool_call") {
    const call = JSON.parse(step.content) as ToolCall;
    return (
      <>
        <p>
          Calls <span className="mono">{call.name}</span>
        </p>
        <dl className="facts args">
          {Object.entries(call.args).map(([name, value]) => (
            <Fragment key={name}>
              <dt className="mono">{name}</dt>
              <dd>{show(value)}</dd>
            </Fragment>
          ))}
        </dl>
      </>
    );
  }
  const result = JSON.parse(step.content) as ToolResult;
  return (
    <details>
      <summary>
        Result of <span className="mono">{result.name}</span>
      </summary>
      <pre>{pretty(result.content)}</pre>
    </details>
  );
}

export function Steps({ steps }: Readonly<{ steps: Resource<Step[]> }>) {
  return (
    <section className="panel">
      <h2>The agent's work</h2>
      {steps.state === "loaded" ? (
        <>
          {steps.data.length === 0 && <p className="muted">No steps yet.</p>}
          <ol className="steps">
            {steps.data.map((step) => (
              <li key={step.step_id} className={`step step-${step.kind}`}>
                <span className="muted step-time">
                  {time.format(new Date(step.created_at))}
                </span>
                <div>
                  <StepBody step={step} />
                </div>
              </li>
            ))}
          </ol>
        </>
      ) : (
        <Pending resource={steps} />
      )}
    </section>
  );
}
