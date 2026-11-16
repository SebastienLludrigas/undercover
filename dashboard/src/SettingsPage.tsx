import {
  startTransition,
  useActionState,
  useState,
  type SubmitEvent,
} from "react";
import { Appearance } from "./Appearance";
import {
  changeSettings,
  failure,
  paths,
  type Measures,
  type ModelAllowed,
  type SettingChange,
  type Settings,
  type SettingValues,
} from "./api";
import { useHandler } from "./auth";
import { PageHeader, Pending } from "./components";
import { ConfirmDialog } from "./ConfirmDialog";
import { moment, money, percent } from "./format";
import { useResource } from "./useResource";

type Unit = "dollars" | "percent" | "points" | "grade" | "agents";

/** One value a handler can change, such as `noise.accuracy`. */
interface Field {
  key: string;
  label: string;
  unit: Unit;
  min: number;
  max?: number;
}

/** Each measure a version is compared on: its key, its name in a label, its
 * name in a table, and its unit. */
const MEASURES: [keyof Measures, string, string, Unit][] = [
  ["accuracy", "accuracy", "Accuracy", "points"],
  ["grade", "the grade", "Grade", "grade"],
  ["cost_per_claim", "cost per claim", "Cost per claim", "percent"],
  ["seconds_per_claim", "time per claim", "Time per claim", "percent"],
];

const FIELDS: Field[] = [
  {
    key: "payout_approval_limit",
    label: "Approval limit",
    unit: "dollars",
    min: 0.01,
  },
  {
    key: "objectives.accuracy",
    label: "Held-out accuracy floor",
    unit: "percent",
    min: 0,
    max: 100,
  },
  {
    key: "objectives.grade",
    label: "Grade floor",
    unit: "grade",
    min: 0,
    max: 3,
  },
  ...["noise", "tolerance"].flatMap((group) =>
    MEASURES.map(([measure, name, , unit]) => ({
      key: `${group}.${measure}`,
      label: `${group === "noise" ? "Noise" : "Tolerance"} on ${name}`,
      unit,
      min: 0,
    })),
  ),
  {
    key: "round_spending_limit",
    label: "Spending limit for each round",
    unit: "dollars",
    min: 0.01,
  },
  {
    key: "round_claim_agents",
    label: "Claim agents at once",
    unit: "agents",
    min: 1,
    max: 25,
  },
];

const GROUPS: Record<keyof SettingValues, string> = {
  payout_approval_limit: "Approval limit",
  objectives: "Business objectives",
  noise: "Noise",
  tolerance: "Tolerance",
  round_spending_limit: "Spending limit for each round",
  round_claim_agents: "Claim agents at once",
};

type Flat = Record<string, number>;

/** The settings as one number for each field, keyed like `noise.accuracy`. */
function flatten(values: SettingValues): Flat {
  const flat: Flat = {
    payout_approval_limit: values.payout_approval_limit,
    "objectives.accuracy": values.objectives.accuracy,
    "objectives.grade": values.objectives.grade,
    round_spending_limit: values.round_spending_limit,
    round_claim_agents: values.round_claim_agents,
  };
  for (const [measure] of MEASURES) {
    flat[`noise.${measure}`] = values.noise[measure];
    flat[`tolerance.${measure}`] = values.tolerance[measure];
  }
  return flat;
}

/** The settings back from one number for each field. */
function unflatten(flat: Flat): SettingValues {
  const measures = (group: string): Measures => ({
    accuracy: flat[`${group}.accuracy`],
    grade: flat[`${group}.grade`],
    cost_per_claim: flat[`${group}.cost_per_claim`],
    seconds_per_claim: flat[`${group}.seconds_per_claim`],
  });
  return {
    payout_approval_limit: flat.payout_approval_limit,
    objectives: {
      accuracy: flat["objectives.accuracy"],
      grade: flat["objectives.grade"],
    },
    noise: measures("noise"),
    tolerance: measures("tolerance"),
    round_spending_limit: flat.round_spending_limit,
    round_claim_agents: flat.round_claim_agents,
  };
}

/** Percentages and points are shown out of 100, and kept as fractions. */
function scale(unit: Unit): number {
  return unit === "percent" || unit === "points" ? 100 : 1;
}

/** A value as the handler types it, such as 60 for 0.6. */
function typed(unit: Unit, value: number): string {
  return String(Math.round(value * scale(unit) * 1e6) / 1e6);
}

/** A value with its unit, such as $1,000.00, 60% or 10 points. */
function shown(unit: Unit, value: number): string {
  if (unit === "dollars") return money(value);
  if (unit === "percent") return percent(value);
  if (unit === "points") return `${typed(unit, value)} points`;
  return String(value);
}

function SettingInput({
  field,
  value,
  disabled,
  onChange,
  labelled,
}: Readonly<{
  field: Field;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
  labelled: boolean;
}>) {
  const input = (
    <input
      id={field.key}
      type="number"
      step="any"
      min={field.min * scale(field.unit)}
      max={field.max}
      required
      disabled={disabled}
      aria-label={labelled ? undefined : field.label}
      value={value}
      onChange={(event) => {
        onChange(event.target.value);
      }}
    />
  );
  return (
    <span className="with-unit">
      <span className="unit prefix">{field.unit === "dollars" && "$"}</span>
      {input}
      {field.unit === "percent" && <span className="unit">%</span>}
      {field.unit === "points" && <span className="unit">points</span>}
      {field.unit === "grade" && <span className="unit">of 3</span>}
    </span>
  );
}

function field(key: string): Field {
  const found = FIELDS.find((each) => each.key === key);
  if (!found) throw new Error(`No setting ${key}`);
  return found;
}

function SettingsForm({
  values,
  onSaved,
}: Readonly<{ values: SettingValues; onSaved: (settings: Settings) => void }>) {
  const handler = useHandler();
  const allowed = handler.can_approve_over_limit;
  const saved = flatten(values);
  const [draft, setDraft] = useState(() =>
    Object.fromEntries(FIELDS.map((f) => [f.key, typed(f.unit, saved[f.key])])),
  );
  const [confirming, setConfirming] = useState(false);
  const [error, send, sending] = useActionState<
    string | null,
    () => Promise<unknown>
  >(failure, null);

  const wanted: Flat = Object.fromEntries(
    FIELDS.map((f) => [f.key, Number(draft[f.key]) / scale(f.unit)]),
  );
  const changed = FIELDS.filter((f) => wanted[f.key] !== saved[f.key]);

  const input = (key: string, labelled = true) => (
    <SettingInput
      field={field(key)}
      value={draft[key]}
      disabled={!allowed}
      labelled={labelled}
      onChange={(value) => {
        setDraft({ ...draft, [key]: value });
      }}
    />
  );
  const row = (key: string) => (
    <div className="setting">
      <label htmlFor={key}>{field(key).label}</label>
      {input(key)}
    </div>
  );

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    setConfirming(true);
  };
  const save = () => {
    setConfirming(false);
    startTransition(() => {
      send(async () => {
        onSaved(await changeSettings(unflatten(wanted)));
      });
    });
  };

  return (
    <form className="settings" onSubmit={submit}>
      {!allowed && (
        <p className="notice">
          {handler.name} can&apos;t change the settings: only a handler who can
          sign off payouts over the limit can.
        </p>
      )}
      <section className="panel" aria-labelledby="payouts">
        <h2 id="payouts">Payouts</h2>
        <p className="muted">
          A payout over the limit waits for a senior handler to sign it off. A
          new limit applies to the decisions recorded after it.
        </p>
        {row("payout_approval_limit")}
      </section>
      <section className="panel" aria-labelledby="objectives">
        <h2 id="objectives">Business objectives</h2>
        <p className="muted">
          The floors a version must stay above on the held-out set: accuracy,
          and the judge&apos;s grade from 0 (F) to 3 (A).
        </p>
        {row("objectives.accuracy")}
        {row("objectives.grade")}
      </section>
      <section className="panel" aria-labelledby="noise-tolerance">
        <h2 id="noise-tolerance">Noise and tolerance</h2>
        <p className="muted">
          A change counts as better when a score improves by more than its
          noise, and as worse when one gets worse by more than its tolerance.
        </p>
        <table className="settings-table measures-table">
          <thead>
            <tr>
              <th>Measure</th>
              <th>Noise</th>
              <th>Tolerance</th>
            </tr>
          </thead>
          <tbody>
            {MEASURES.map(([measure, , name]) => (
              <tr key={measure}>
                <th scope="row">{name}</th>
                <td>{input(`noise.${measure}`, false)}</td>
                <td>{input(`tolerance.${measure}`, false)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="panel" aria-labelledby="rounds">
        <h2 id="rounds">Improvement rounds</h2>
        <p className="muted">
          What a round may spend on the model, and how many claim agents work at
          once in its evaluations.
        </p>
        {row("round_spending_limit")}
        {row("round_claim_agents")}
      </section>
      {allowed && (
        <div className="form-actions">
          <button
            type="submit"
            className="primary"
            disabled={changed.length === 0 || sending}
          >
            Save changes
          </button>
          {error === "" && <p className="muted">Settings saved.</p>}
          {error === null && changed.length === 0 && (
            <p className="muted">Change a setting above to save it.</p>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </div>
      )}
      <ConfirmDialog
        open={confirming}
        title="Save these changes?"
        confirm="Save changes"
        onConfirm={save}
        onCancel={() => {
          setConfirming(false);
        }}
      >
        <ul>
          {changed.map((f) => (
            <li key={f.key}>
              {`${f.label}: ${shown(f.unit, saved[f.key])} to ${shown(f.unit, wanted[f.key])}`}
            </li>
          ))}
        </ul>
        <p className="muted">They are recorded with your name and the time.</p>
      </ConfirmDialog>
    </form>
  );
}

function ModelsAllowed({
  models,
}: Readonly<{ models: Record<string, ModelAllowed> }>) {
  return (
    <section className="panel" aria-labelledby="models">
      <h2 id="models">Models allowed</h2>
      <p className="muted">
        The models the claim agent may use, set in <code>data/models.json</code>
        .
      </p>
      <table aria-label="Models allowed">
        <thead>
          <tr>
            <th>Model</th>
            <th>Reasoning efforts</th>
            <th className="amount">Input, per million tokens</th>
            <th className="amount">Output, per million tokens</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(models).map(([name, model]) => (
            <tr key={name}>
              <td className="mono">{name}</td>
              <td>{model.reasoning_efforts.join(", ")}</td>
              <td className="mono amount">
                {money(model.price_per_million_tokens.input)}
              </td>
              <td className="mono amount">
                {money(model.price_per_million_tokens.output)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** A changed setting's new value with its units, such as $1,500.00. */
function changedValue(change: SettingChange): string {
  const { key, value } = change;
  if (typeof value === "number") return shown(field(key).unit, value);
  const numbers: Flat = { ...value };
  return FIELDS.filter((f) => f.key.startsWith(`${key}.`))
    .map((f) => {
      const number = numbers[f.key.slice(key.length + 1)];
      return `${f.label}: ${shown(f.unit, number)}`;
    })
    .join(", ");
}

function Changes({ changes }: Readonly<{ changes: SettingChange[] }>) {
  return (
    <section className="panel" aria-labelledby="changes">
      <h2 id="changes">Changes</h2>
      {changes.length === 0 ? (
        <p className="muted">No setting has been changed yet.</p>
      ) : (
        <table aria-label="Changes">
          <thead>
            <tr>
              <th>When</th>
              <th>Setting</th>
              <th>New value</th>
              <th>Changed by</th>
            </tr>
          </thead>
          <tbody>
            {changes.map((change) => (
              <tr key={change.change_id}>
                <td className="nowrap">{moment(change.changed_at)}</td>
                <td>{GROUPS[change.key]}</td>
                <td>{changedValue(change)}</td>
                <td>{change.changed_by}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function SettingsSections({ loaded }: Readonly<{ loaded: Settings }>) {
  const [saved, setSaved] = useState<Settings | null>(null);
  const settings = saved ?? loaded;
  return (
    <>
      <SettingsForm values={settings.values} onSaved={setSaved} />
      <ModelsAllowed models={settings.models_allowed} />
      <Changes changes={settings.changes} />
      <section className="panel" aria-labelledby="appearance">
        <h2 id="appearance">Appearance</h2>
        <p className="muted">How the dashboard looks in this browser.</p>
        <Appearance />
      </section>
    </>
  );
}

export function SettingsPage() {
  const page = useResource<Settings>(paths.settings, false);
  return (
    <>
      <PageHeader title="Settings">
        The approval limit and how the improver judges a change, which a handler
        who can sign off payouts over the limit can change, the models the claim
        agent may use, and how the dashboard looks.
      </PageHeader>
      {page.state === "loaded" ? (
        <SettingsSections loaded={page.data} />
      ) : (
        <Pending resource={page} />
      )}
    </>
  );
}
