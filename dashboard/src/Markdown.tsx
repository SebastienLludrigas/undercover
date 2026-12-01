import type { ComponentProps } from "react";
import ReactMarkdown, { type ExtraProps } from "react-markdown";
import { Link } from "react-router";
import remarkGfm from "remark-gfm";

/** A node of the markdown's syntax tree, as far as the claim links need it. */
interface MarkdownNode {
  type: string;
  value?: string;
  url?: string;
  children?: MarkdownNode[];
}

const CLAIM_ID = /CLM-\d{4}/g;

/** A text node split at each claim id, each id a link to its claim's page. */
function linkedText(value: string): MarkdownNode[] {
  const nodes: MarkdownNode[] = [];
  let from = 0;
  for (const found of value.matchAll(CLAIM_ID)) {
    const at = found.index;
    if (at > from) nodes.push({ type: "text", value: value.slice(from, at) });
    nodes.push({
      type: "link",
      url: `/claims/${found[0]}`,
      children: [{ type: "text", value: found[0] }],
    });
    from = at + found[0].length;
  }
  if (from < value.length)
    nodes.push({ type: "text", value: value.slice(from) });
  return nodes;
}

/** Link each claim id in a node's text, leaving links and code as they are:
 * code is no text node, and a link's text is left alone. */
function linkClaims(node: MarkdownNode): void {
  if (!node.children || node.type === "link" || node.type === "linkReference")
    return;
  node.children = node.children.flatMap((child) => {
    if (child.type === "text" && child.value) return linkedText(child.value);
    linkClaims(child);
    return [child];
  });
}

/** The remark plugin that links the claim ids in an answer's text. */
function remarkClaimLinks() {
  return linkClaims;
}

/** A link: one to a page of the dashboard through the router, so the sidebar
 * keeps its conversation, a claim's in mono, any other in a new tab. */
function MarkdownLink({
  href = "",
  children,
}: ComponentProps<"a"> & ExtraProps) {
  if (href.startsWith("/")) {
    const mono = href.startsWith("/claims/") ? "mono" : undefined;
    return (
      <Link to={href} className={mono}>
        {children}
      </Link>
    );
  }
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

/** A table in a panel of its own that scrolls sideways when it doesn't fit. */
function MarkdownTable({ children }: ComponentProps<"table"> & ExtraProps) {
  return (
    <div className="markdown-table">
      <table>{children}</table>
    </div>
  );
}

/** The Copilot's answer as markdown, with tables, and each claim id linked to
 * its claim's page. */
export function Markdown({ text }: Readonly<{ text: string }>) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkClaimLinks]}
        components={{ a: MarkdownLink, table: MarkdownTable }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
