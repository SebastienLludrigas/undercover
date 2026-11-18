import { useState } from "react";
import {
  paths,
  startRound,
  type ConfigurationVersion,
  type RecipeVersion,
  type Round,
  type Scores,
} from "./api";
import { useHandler } from "./auth";
import { PageHeader, Pending, RoundBadge, VersionBadge } from "./components";
import { ConfirmedAction } from "./ConfirmDialog";
import { DiffView } from "./DiffView";
import { cost, grade, moment, percent } from "./format";
import { RoundPanel } from "./RoundPanel";
import { ScoreChart } from "./ScoreChart";
import { stillLoading, useResource, type Resource } from "./useResource";

/** A held-out measure before and after a round, such as 64% → 80%. */
function beforeAfter(
  round: Round,
  measure: (scores: Scores) => number | null,
  format: (value: number) => string,
): string {
  const shown = (scores: Scores | null) => {
    const value = scores ? measure(scores) : null;
    return value === null ? "—" : format(value);
  };
  if (!round.held_out_before && !round.held_out_after) return "—";
  return `${shown(round.held_out_before)} → ${shown(round.held_out_after)}`;
}

function RoundsTable({ rounds }: Readonly<{ rounds: Round[] }>) {
  return (
    <section className="panel table-panel" aria-labelledby="rounds">
      <h2 id="rounds">Rounds</h2>
      <table aria-label="Rounds">
        <thead>
          <tr>
            <th>Round</th>
            <th>Stage</th>
            <th>Started</th>
            <th>Version tried</th>
            <th className="amount">Held-out accuracy</th>
            <th className="amount">Held-out grade</th>
            <th>Verdict</th>
            <th className="amount">Cost</th>
          </tr>
        </thead>
        <tbody>
          {rounds.map((round) => (
            <tr key={round.round_id}>
              <td className="mono">{round.round_no}</td>
              <td>
                <RoundBadge stage={round.stage} />
              </td>
              <td>
                {round.started_by}
                <br />
                <span className="muted nowrap">{moment(round.started_at)}</span>
              </td>
              <td className="mono">{round.version ?? "—"}</td>
              <td className="mono amount">
                {beforeAfter(round, (s) => s.accuracy, percent)}
              </td>
              <td className="mono amount">
                {beforeAfter(round, (s) => s.grade, grade)}
              </td>
              <td>
                {round.verdict ? (
                  <>
                    <VersionBadge
                      version={{ status: round.verdict, current: false }}
                    />
                    <br />
                    <span className="muted">{round.why}</span>
                  </>
                ) : (
                  <span className="muted">None yet</span>
                )}
              </td>
              <td className="mono amount">{cost(round.cost)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Charts({
  versions,
  objectives,
}: Readonly<{
  versions: ConfigurationVersion[];
  objectives: { accuracy: number; grade: number } | null;
}>) {
  const tried = versions
    .flatMap((v) =>
      v.scores.held_out ? [[v.version, v.scores.held_out] as const] : [],
    )
    .sort(([a], [b]) => a - b);
  if (tried.length === 0) {
    return (
      <p className="muted">
        No version has held-out scores yet: a round's evaluations give them.
      </p>
    );
  }
  const accuracy = tried.map(([version, s]) => ({
    version,
    value: s.accuracy,
  }));
  const grades = tried.flatMap(([version, s]) =>
    s.grade === null ? [] : [{ version, value: s.grade }],
  );
  return (
    <div className="charts">
      <ScoreChart
        title="Held-out accuracy"
        points={accuracy}
        max={1}
        floor={objectives?.accuracy ?? null}
        format={percent}
      />
      <ScoreChart
        title="Held-out grade"
        points={grades}
        max={3}
        floor={objectives?.grade ?? null}
        format={grade}
      />
    </div>
  );
}

function RecipeVersions({ recipes }: Readonly<{ recipes: RecipeVersion[] }>) {
  const [shown, setShown] = useState<number | null>(null);
  const showing = recipes.find((recipe) => recipe.version === shown);
  return (
    <>
      <section className="panel table-panel" aria-labelledby="recipes">
        <h2 id="recipes">Recipe versions</h2>
        <table aria-label="Recipe versions">
          <thead>
            <tr>
              <th>Version</th>
              <th>Reason</th>
              <th>Proposed by</th>
              <th>Approved</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {recipes.map((recipe) => (
              <tr key={recipe.version}>
                <td className="mono">{recipe.version}</td>
                <td>{recipe.reason}</td>
                <td>{recipe.proposed_by}</td>
                <td>
                  {recipe.approved_by}
                  <br />
                  <span className="muted nowrap">
                    {moment(recipe.approved_at)}
                  </span>
                </td>
                <td className="nowrap">
                  {recipe.change ? (
                    <button
                      type="button"
                      className="link-button"
                      onClick={() => {
                        setShown(recipe.version);
                      }}
                    >
                      What changed{" "}
                      <span className="sr-only">
                        in recipe version {recipe.version}
                      </span>
                    </button>
                  ) : (
                    <span className="muted">The first version</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {showing?.change && (
        <section className="panel" aria-labelledby="recipe-change">
          <h3 id="recipe-change">Recipe version {showing.version}</h3>
          <p className="muted">
            Changed from version {showing.change.from_version}
          </p>
          <DiffView diff={showing.change.recipe} />
        </section>
      )}
    </>
  );
}

function StartRound({ allowed }: Readonly<{ allowed: boolean }>) {
  return (
    <ConfirmedAction
      label="Start a round"
      title="Start a round?"
      confirm="Start the round"
      className="primary"
      disabled={!allowed}
      action={startRound}
    >
      <p>
        The improver runs the evaluations the current version still needs, reads
        the results and proposes a change for a handler to approve. The round
        works to the settings as they stand now.
      </p>
    </ConfirmedAction>
  );
}

function Rounds({
  rounds,
  allowed,
}: Readonly<{ rounds: Round[]; allowed: boolean }>) {
  const latest = rounds.at(0);
  return (
    <>
      {latest?.status !== "open" && (
        <div className="form-actions">
          <StartRound allowed={allowed} />
        </div>
      )}
      {latest ? (
        <>
          <RoundPanel round={latest} allowed={allowed} />
          <RoundsTable rounds={rounds} />
        </>
      ) : (
        <p className="muted">No round has run yet.</p>
      )}
    </>
  );
}

function Improvement({
  rounds,
  versions,
  recipes,
  allowed,
}: Readonly<{
  rounds: Resource<Round[]>;
  versions: Resource<ConfigurationVersion[]>;
  recipes: Resource<RecipeVersion[]>;
  allowed: boolean;
}>) {
  const latest = rounds.state === "loaded" ? rounds.data.at(0) : undefined;
  return (
    <>
      {rounds.state === "loaded" ? (
        <Rounds rounds={rounds.data} allowed={allowed} />
      ) : (
        <Pending resource={rounds} />
      )}
      <section className="panel" aria-labelledby="charts">
        <h2 id="charts">Held-out scores of each version</h2>
        {versions.state === "loaded" ? (
          <Charts
            versions={versions.data}
            objectives={latest?.settings.objectives ?? null}
          />
        ) : (
          <Pending resource={versions} />
        )}
      </section>
      {recipes.state === "loaded" ? (
        <RecipeVersions recipes={recipes.data} />
      ) : (
        <Pending resource={recipes} />
      )}
    </>
  );
}

export function ImprovementPage() {
  const handler = useHandler();
  const allowed = handler.can_approve_over_limit;
  const rounds = useResource<Round[]>(paths.rounds, true);
  const versions = useResource<ConfigurationVersion[]>(
    paths.configuration,
    true,
  );
  const recipes = useResource<RecipeVersion[]>(paths.recipes, true);
  const loading = stillLoading(rounds, versions, recipes);
  return (
    <>
      <PageHeader title="Improvement">
        Rounds of the improver: it reads the evaluations, proposes a better
        version of the claim agent for a handler to approve, and UnderCover's
        rule keeps it or rolls it back.
      </PageHeader>
      {!allowed && (
        <p className="notice">
          {handler.name} can't start or stop a round, or approve or reject a
          proposal: only a handler who can sign off payouts over the limit can.
        </p>
      )}
      {loading ? (
        <Pending resource={loading} />
      ) : (
        <Improvement
          rounds={rounds}
          versions={versions}
          recipes={recipes}
          allowed={allowed}
        />
      )}
    </>
  );
}
