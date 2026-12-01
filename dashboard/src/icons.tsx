import type { ReactNode } from "react";
import type { ToolKind } from "./copilotTypes";

/** A 16-pixel line icon in the text's color, hidden from screen readers: its
 * label is beside it. */
function Icon({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <svg
      className="icon"
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

/** The paths of each kind of card's icon. */
const KIND_PATHS: Record<ToolKind, ReactNode> = {
  claims: (
    <>
      <path d="M4 1.75h5.5L12 4.25v10H4z" />
      <path d="M6.5 7.5h3M6.5 10h3" />
    </>
  ),
  customers: (
    <>
      <circle cx="8" cy="5.5" r="2.75" />
      <path d="M3 14.25c.75-2.75 2.75-4 5-4s4.25 1.25 5 4" />
    </>
  ),
  context: (
    <>
      <path d="M2.5 3c2-.75 3.75-.5 5.5.75v10C6.25 12.5 4.5 12.25 2.5 13z" />
      <path d="M13.5 3c-2-.75-3.75-.5-5.5.75v10c1.75-1.25 3.5-1.5 5.5-.75z" />
    </>
  ),
  work: (
    <>
      <circle cx="8" cy="8" r="6" />
      <path d="M8 4.5V8l2.5 1.5" />
    </>
  ),
  memory: (
    <>
      <path d="M4 1.75h8v12.5l-4-3-4 3z" />
    </>
  ),
  action: <path d="M9 1.5 3.5 9H8l-1 5.5L12.5 7H8z" />,
};

/** The icon of a card's kind. */
export function KindIcon({ kind }: Readonly<{ kind: ToolKind }>) {
  return <Icon>{KIND_PATHS[kind]}</Icon>;
}

/** The Copilot's icon, on its collapsed tab. */
export function CopilotIcon() {
  return (
    <Icon>
      <path d="M2.5 3.5h11v7.5H8.5L5 13.75V11H2.5z" />
      <path d="M8 5.25 8.6 6.9l1.65.6-1.65.6L8 9.75l-.6-1.65-1.65-.6 1.65-.6z" />
    </Icon>
  );
}

/** An arrow, on the button that sends a message. */
export function SendIcon() {
  return (
    <Icon>
      <path d="M2.5 8h10M8.5 4l4 4-4 4" />
    </Icon>
  );
}

/** A chevron, on the button that collapses the sidebar. */
export function CollapseIcon() {
  return (
    <Icon>
      <path d="M6 3.5 10.5 8 6 12.5" />
    </Icon>
  );
}
