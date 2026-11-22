import { Fragment } from "react";
import type { Step } from "./api";
import { Pending } from "./components";
import type { Resource } from "./useResource";

interface ToolCall {
  name: string;
  args: Record<string, unknown>;
}

export interface ToolResult {
  name: string;
  content: string;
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
