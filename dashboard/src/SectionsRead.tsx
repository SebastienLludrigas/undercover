import type { Step } from "./api";
import { Pending } from "./components";
import type { ToolResult } from "./Steps";
import type { Resource } from "./useResource";

interface Section {
  document: "policy_wording" | "claims_manual";
  number: number;
  title: string;
}

const DOCUMENTS: Record<Section["document"], string> = {
  policy_wording: "Policy wording",
  claims_manual: "Claims manual",
};

/** The section in a read_section result, or null when the read was refused. */
function section(content: string): Section | null {
  try {
    const found = JSON.parse(content) as Partial<Section>;
    return found.title ? (found as Section) : null;
  } catch {
    return null;
  }
}

/** The sections the agent read, in the order it read them, once each. */
function sectionsRead(steps: Step[]): Section[] {
  const found = new Map<string, Section>();
  for (const step of steps) {
    if (step.kind !== "tool_result") continue;
    const result = JSON.parse(step.content) as ToolResult;
    if (result.name !== "read_section") continue;
    const read = section(result.content);
    if (!read) continue;
    const key = `${read.document} ${String(read.number)}`;
    if (!found.has(key)) found.set(key, read);
  }
  return [...found.values()];
}

export function SectionsRead({ steps }: Readonly<{ steps: Resource<Step[]> }>) {
  if (steps.state !== "loaded") return <Pending resource={steps} />;
  const sections = sectionsRead(steps.data);
  return (
    <section className="panel">
      <h2>What the agent read</h2>
      {sections.length === 0 && <p className="muted">Nothing read yet.</p>}
      <ol className="sections-read">
        {sections.map(({ document, number, title }) => (
          <li key={`${document} ${String(number)}`}>
            <span className="muted">{DOCUMENTS[document]}</span> {number}.{" "}
            {title}
          </li>
        ))}
      </ol>
    </section>
  );
}
