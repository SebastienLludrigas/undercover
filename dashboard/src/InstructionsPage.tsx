import { Pending } from "./components";
import { useResource } from "./useResource";

export function InstructionsPage() {
  const page = useResource<{ instructions: string }>("/instructions", false);
  if (page.state !== "loaded") return <Pending resource={page} />;
  return (
    <>
      <h1>Agent instructions</h1>
      <p className="lede">
        What the UnderCover Agent reads before it works a claim: its
        instructions, then the policy wording.
      </p>
      <section className="panel instructions">{page.data.instructions}</section>
    </>
  );
}
