import { paths } from "./api";
import { Pending } from "./components";
import { useResource } from "./useResource";

export function InstructionsPage() {
  const page = useResource<{ claim: string }>(paths.instructions, false);
  if (page.state !== "loaded") return <Pending resource={page} />;
  return (
    <>
      <h1>Agent instructions</h1>
      <p className="lede">
        What each claim agent reads before it works a claim. It looks up the
        policy wording and the claims manual section by section as it goes.
      </p>
      <section className="panel">
        <h2>Working a claim</h2>
        <div className="instructions">{page.data.claim}</div>
      </section>
    </>
  );
}
