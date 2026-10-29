import { paths } from "./api";
import { Pending } from "./components";
import { useResource } from "./useResource";

export function InstructionsPage() {
  const page = useResource<{ queue: string; claim: string }>(
    paths.instructions,
    false,
  );
  if (page.state !== "loaded") return <Pending resource={page} />;
  return (
    <>
      <h1>Agent instructions</h1>
      <p className="lede">
        What the UnderCover Agent reads before it works: its instructions for
        running the queue and for working a claim. It looks up the policy
        wording and the claims manual section by section as it goes.
      </p>
      <div className="stack">
        <section className="panel">
          <h2>Running the queue</h2>
          <div className="instructions">{page.data.queue}</div>
        </section>
        <section className="panel">
          <h2>Working a claim</h2>
          <div className="instructions">{page.data.claim}</div>
        </section>
      </div>
    </>
  );
}
