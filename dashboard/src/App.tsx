import { Link, Navigate, NavLink, Route, Routes, useMatch } from "react-router";
import { paths, type Handler } from "./api";
import { HandlerContext, signOut, useSession } from "./auth";
import { ClaimPage } from "./ClaimPage";
import { Loader, Pending } from "./components";
import { Copilot } from "./Copilot";
import { ConfigurationPage } from "./ConfigurationPage";
import { EvaluationPage } from "./EvaluationPage";
import { ImprovementPage } from "./ImprovementPage";
import { QueuePage } from "./QueuePage";
import { ScoreboardPage } from "./ScoreboardPage";
import { SettingsPage } from "./SettingsPage";
import { SignInPage } from "./SignInPage";
import { useResource } from "./useResource";

function SignedOut() {
  return (
    <Routes>
      <Route path="/sign-in" element={<SignInPage />} />
      <Route path="*" element={<Navigate to="/sign-in" replace />} />
    </Routes>
  );
}

/** The queue's link, which shows where you are on the queue and on a claim. */
function QueueLink() {
  const queue = useMatch("/");
  const claim = useMatch("/claims/:claimId");
  const here = queue !== null || claim !== null;
  return (
    <Link
      to="/"
      className={here ? "active" : undefined}
      aria-current={here ? "page" : undefined}
    >
      Queue
    </Link>
  );
}

function Header({ handler }: Readonly<{ handler: Handler }>) {
  return (
    <header className="header">
      <Link to="/" className="brand">
        UnderCover
      </Link>
      <span className="tagline">Travel insurance claims</span>
      <nav>
        <QueueLink />
        <NavLink to="/scoreboard">Scoreboard</NavLink>
        <NavLink to="/improvement">Improvement</NavLink>
        <NavLink to="/configuration">Configuration</NavLink>
        <NavLink to="/settings">Settings</NavLink>
      </nav>
      <span className="signed-in">
        <span>{handler.name}</span>
        <span className="muted">{handler.role}</span>
      </span>
      <button type="button" className="sign-out" onClick={() => void signOut()}>
        Sign out
      </button>
    </header>
  );
}

function SignedIn() {
  const handler = useResource<Handler>(paths.signedInHandler, false);
  if (handler.state === "refused") {
    return (
      <main>
        <Pending resource={handler} />
        <button
          type="button"
          className="secondary"
          onClick={() => void signOut()}
        >
          Sign out
        </button>
      </main>
    );
  }
  if (handler.state !== "loaded") return <Pending resource={handler} />;
  return (
    <HandlerContext value={handler.data}>
      <div className="shell">
        <Header handler={handler.data} />
        <div className="workspace">
          <div className="page">
            <main>
              <Routes>
                <Route path="/" element={<QueuePage />} />
                <Route path="/claims/:claimId" element={<ClaimPage />} />
                <Route path="/scoreboard" element={<ScoreboardPage />} />
                <Route path="/scoreboard/:runId" element={<EvaluationPage />} />
                <Route path="/improvement" element={<ImprovementPage />} />
                <Route path="/configuration" element={<ConfigurationPage />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="/sign-in" element={<Navigate to="/" replace />} />
              </Routes>
            </main>
          </div>
          <Copilot />
        </div>
      </div>
    </HandlerContext>
  );
}

export function App() {
  const session = useSession();
  if (session === undefined) return <Loader />;
  return session ? <SignedIn /> : <SignedOut />;
}
