import type { Step } from "./api";
import { Pending } from "./components";
import { date } from "./format";
import type { Lookup, Source } from "./Steps";
import type { Resource } from "./useResource";

interface FileUsed {
  source: Source;
  looked: string[];
}

/** Everything the agent looked up in the context layer, once each, by file, in
 * the order the files were first used. */
function contextUsed(steps: Step[]): FileUsed[] {
  const files = new Map<string, FileUsed>();
  for (const step of steps) {
    if (step.kind !== "lookup") continue;
    const lookup = JSON.parse(step.content) as Lookup;
    for (const source of lookup.sources) {
      const used = files.get(source.file) ?? { source, looked: [] };
      if (!used.looked.includes(lookup.what)) used.looked.push(lookup.what);
      files.set(source.file, used);
    }
  }
  return [...files.values()];
}

export function ContextUsed({ steps }: Readonly<{ steps: Resource<Step[]> }>) {
  if (steps.state !== "loaded") return <Pending resource={steps} />;
  const files = contextUsed(steps.data);
  return (
    <section className="panel">
      <h2>Context used</h2>
      {files.length === 0 && <p className="muted">Nothing looked up yet.</p>}
      {files.map(({ source, looked }) => (
        <div key={source.file} className="context-file">
          <h3 className="mono">{source.file}</h3>
          <p className="muted">
            {source.system}, kept by {source.owner}, reviewed{" "}
            {date(source.reviewed)}
          </p>
          <ul>
            {looked.map((what) => (
              <li key={what}>{what}</li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
