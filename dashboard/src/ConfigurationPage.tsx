import { useState } from "react";
import { paths, type ConfigurationVersion } from "./api";
import { PageHeader, Pending, VersionBadge } from "./components";
import { BeforeAfter, DiffView } from "./DiffView";
import { moment } from "./format";
import { useResource } from "./useResource";

function CurrentVersion({
  version,
}: Readonly<{ version: ConfigurationVersion }>) {
  return (
    <section className="panel" aria-labelledby="current-version">
      <h2 id="current-version">Current version</h2>
      <p className="version-title">
        <strong>Version {version.version}</strong>{" "}
        <VersionBadge version={version} />
      </p>
      <dl className="fact-groups">
        <div>
          <dt>Model</dt>
          <dd className="mono">{version.model}</dd>
        </div>
        <div>
          <dt>Reasoning effort</dt>
          <dd className="mono">{version.reasoning_effort}</dd>
        </div>
        <div>
          <dt>Approved</dt>
          <dd>
            {version.approved_by}, {moment(version.approved_at)}
          </dd>
        </div>
      </dl>
      <h3>Instructions</h3>
      <div className="instructions">{version.instructions}</div>
    </section>
  );
}

function VersionsTable({
  versions,
  onShow,
}: Readonly<{
  versions: ConfigurationVersion[];
  onShow: (version: number) => void;
}>) {
  return (
    <section className="panel table-panel" aria-labelledby="versions">
      <h2 id="versions">Versions</h2>
      <table aria-label="Versions">
        <thead>
          <tr>
            <th>Version</th>
            <th>Status</th>
            <th>Model</th>
            <th>Reasoning effort</th>
            <th>Reason</th>
            <th>Proposed by</th>
            <th>Approved</th>
            <th>Change</th>
          </tr>
        </thead>
        <tbody>
          {versions.map((version) => (
            <tr key={version.version}>
              <td className="mono">{version.version}</td>
              <td>
                <VersionBadge version={version} />
              </td>
              <td className="mono">{version.model}</td>
              <td className="mono">{version.reasoning_effort}</td>
              <td>{version.reason}</td>
              <td>{version.proposed_by}</td>
              <td>
                {version.approved_by}
                <br />
                <span className="muted nowrap">
                  {moment(version.approved_at)}
                </span>
              </td>
              <td className="nowrap">
                {version.change ? (
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => {
                      onShow(version.version);
                    }}
                  >
                    What changed{" "}
                    <span className="sr-only">
                      in version {version.version}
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
  );
}

function VersionChange({
  version,
}: Readonly<{ version: ConfigurationVersion }>) {
  const { change } = version;
  if (!change) return null;
  return (
    <section className="panel" aria-labelledby="version-change">
      <h2 id="version-change">Version {version.version}</h2>
      <p className="muted">Changed from version {change.from_version}</p>
      <dl className="fact-groups">
        <BeforeAfter label="Model" values={change.model} />
        <BeforeAfter
          label="Reasoning effort"
          values={change.reasoning_effort}
        />
        <div>
          <dt>Reason</dt>
          <dd>{version.reason}</dd>
        </div>
        {version.why && (
          <div>
            <dt>Verdict</dt>
            <dd>{version.why}</dd>
          </div>
        )}
      </dl>
      <h3>Instructions</h3>
      <DiffView diff={change.instructions} />
    </section>
  );
}

function Versions({
  versions,
}: Readonly<{ versions: ConfigurationVersion[] }>) {
  const [shown, setShown] = useState<number | null>(null);
  const current = versions.find((version) => version.current);
  const showing = versions.find((version) => version.version === shown);
  return (
    <>
      {current && <CurrentVersion version={current} />}
      <VersionsTable versions={versions} onShow={setShown} />
      {showing && <VersionChange version={showing} />}
    </>
  );
}

export function ConfigurationPage() {
  const page = useResource<ConfigurationVersion[]>(paths.configuration, false);
  return (
    <>
      <PageHeader title="Configuration">
        What each claim agent is built from: its instructions, model and
        reasoning effort, kept in versions. Dispatches and Scoreboard
        evaluations use the current version.
      </PageHeader>
      {page.state === "loaded" ? (
        <Versions versions={page.data} />
      ) : (
        <Pending resource={page} />
      )}
    </>
  );
}
