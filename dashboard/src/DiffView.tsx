import type { Diff } from "./api";

/** The lines that changed between two texts: additions and removals in color,
 * with a little context around them. */
export function DiffView({ diff }: Readonly<{ diff: Diff }>) {
  if (diff.length === 0) {
    return <p className="muted">The text is the same.</p>;
  }
  return (
    <div className="diff">
      {diff.map((hunk, h) => (
        <div className="hunk" key={h}>
          {hunk.map((line, n) => {
            const key = `${String(h)}-${String(n)}`;
            if (line.kind === "added") return <ins key={key}>{line.text}</ins>;
            if (line.kind === "removed")
              return <del key={key}>{line.text}</del>;
            return <span key={key}>{line.text}</span>;
          })}
        </div>
      ))}
    </div>
  );
}

/** A value before and after a change, such as a model. */
export function BeforeAfter({
  label,
  values: [before, after],
}: Readonly<{ label: string; values: [string, string] }>) {
  return (
    <div className="before-after">
      <dt>{label}</dt>
      <dd>
        {before === after ? (
          <>
            <span className="mono">{after}</span>{" "}
            <span className="muted">(no change)</span>
          </>
        ) : (
          <>
            <del className="mono">{before}</del>
            <span aria-hidden="true"> → </span>
            <ins className="mono">{after}</ins>
          </>
        )}
      </dd>
    </div>
  );
}
