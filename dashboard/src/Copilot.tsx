import {
  type KeyboardEvent,
  type SubmitEvent,
  startTransition,
  useActionState,
  useEffect,
  useState,
} from "react";
import { failure, get, paths, sendMessage, startConversation } from "./api";
import { useHandler } from "./auth";
import type { Conversation, ConversationListed } from "./copilotTypes";
import { CopilotTurn } from "./CopilotTurn";
import { CollapseIcon, CopilotIcon, SendIcon } from "./icons";

const KEY = "copilot";

/** How often the conversation is read while its last turn works. */
const READ_MS = 1000;

const SUGGESTED = [
  "What needs me today?",
  "How did the latest dispatch go?",
  "Are we meeting the success criteria we agreed?",
  "What does the policy wording say about baggage delays?",
];

/** Whether this browser keeps the sidebar open: open until collapsed. */
function savedOpen(): boolean {
  return localStorage.getItem(KEY) !== "collapsed";
}

interface Read {
  conversation: Conversation;
  at: number;
}

/** The open conversation and when it was read, read again every second while
 * its last turn works; `asked` reads it again after a message or an answer. */
function useConversation(conversationId: string | null, asked: number) {
  const [read, setRead] = useState<Read | null>(null);
  useEffect(() => {
    if (conversationId === null) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () => {
      get<Conversation>(paths.conversation(conversationId)).then(
        (conversation) => {
          if (!active) return;
          setRead({ conversation, at: Date.now() });
          if (conversation.turns.at(-1)?.status === "working") {
            timer = setTimeout(load, READ_MS);
          }
        },
        () => {
          if (active) timer = setTimeout(load, READ_MS);
        },
      );
    };
    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [conversationId, asked]);
  if (conversationId === null) return null;
  return read?.conversation.conversation_id === conversationId ? read : null;
}

/** The handler's earlier conversations, newest started first, read again after
 * each message. */
function useEarlier(asked: number): ConversationListed[] {
  const [earlier, setEarlier] = useState<ConversationListed[]>([]);
  useEffect(() => {
    let active = true;
    get<ConversationListed[]>(paths.conversations).then(
      (listed) => {
        if (active) setEarlier(listed);
      },
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [asked]);
  return earlier;
}

function Earlier({
  conversations,
  onOpen,
}: Readonly<{
  conversations: ConversationListed[];
  onOpen: (conversationId: string) => void;
}>) {
  if (conversations.length === 0) return null;
  return (
    <details className="earlier">
      <summary>Earlier conversations</summary>
      <ul>
        {conversations.map((listed) => (
          <li key={listed.conversation_id}>
            <button
              type="button"
              className="link-button"
              onClick={() => {
                onOpen(listed.conversation_id);
              }}
            >
              {listed.title}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Greeting({
  firstName,
  onAsk,
}: Readonly<{ firstName: string; onAsk: (message: string) => void }>) {
  return (
    <div className="greeting">
      <p>Hello {firstName}. What can I help you with?</p>
      <div className="suggested">
        {SUGGESTED.map((question) => (
          <button
            key={question}
            type="button"
            className="secondary"
            onClick={() => {
              onAsk(question);
            }}
          >
            {question}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Send with Enter; Shift+Enter starts a new line. */
function sendOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
  if (event.key !== "Enter" || event.shiftKey) return;
  event.preventDefault();
  event.currentTarget.form?.requestSubmit();
}

/** The UnderCover Copilot, in a sidebar on every signed-in page: a new
 * conversation on each page load, the earlier ones to open, and the message
 * box. Collapsed, it's a slim tab, as this browser remembers. */
export function Copilot() {
  const handler = useHandler();
  const [open, setOpen] = useState(savedOpen);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [asked, setAsked] = useState(0);
  const [draft, setDraft] = useState("");
  const [error, act, sending] = useActionState(failure, "");
  const read = useConversation(conversationId, asked);
  const earlier = useEarlier(asked);

  const collapse = () => {
    localStorage.setItem(KEY, "collapsed");
    setOpen(false);
  };

  const expand = () => {
    localStorage.removeItem(KEY);
    setOpen(true);
  };

  const ask = (message: string) => {
    startTransition(() => {
      act(async () => {
        try {
          const started = conversationId
            ? await sendMessage(conversationId, message)
            : await startConversation(message);
          setConversationId(started.conversation_id);
          setDraft("");
        } finally {
          setAsked((count) => count + 1);
        }
      });
    });
  };

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (draft.trim()) ask(draft.trim());
  };

  if (!open) {
    return (
      <aside className="copilot collapsed" aria-label="Copilot">
        <button
          type="button"
          className="copilot-tab"
          aria-label="Open the Copilot"
          title="Open the Copilot"
          onClick={() => {
            expand();
          }}
        >
          <CopilotIcon />
        </button>
      </aside>
    );
  }

  const turns = read?.conversation.turns ?? [];
  const last = turns.at(-1)?.status;
  const waiting = last === "waiting";
  return (
    <aside className="copilot" aria-label="Copilot">
      <div className="copilot-top">
        <span className="copilot-name">
          <CopilotIcon /> Copilot
        </span>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setConversationId(null);
          }}
        >
          New conversation
        </button>
        <button
          type="button"
          className="copilot-collapse"
          aria-label="Collapse the Copilot"
          onClick={() => {
            collapse();
          }}
        >
          <CollapseIcon />
        </button>
      </div>
      <Earlier conversations={earlier} onOpen={setConversationId} />
      <div className="copilot-conversation">
        {conversationId === null ? (
          <Greeting firstName={handler.name.split(" ")[0]} onAsk={ask} />
        ) : (
          turns.map((turn) => (
            <CopilotTurn
              key={turn.turn_id}
              turn={turn}
              now={read?.at ?? 0}
              onAnswered={() => {
                setAsked((count) => count + 1);
              }}
            />
          ))
        )}
      </div>
      <form className="message-box" onSubmit={submit}>
        <label className="sr-only" htmlFor="copilot-message">
          Ask the Copilot
        </label>
        <textarea
          id="copilot-message"
          rows={2}
          value={draft}
          placeholder={
            waiting ? "Answer the confirmation above first" : "Ask the Copilot"
          }
          disabled={sending || waiting || last === "working"}
          onChange={(event) => {
            setDraft(event.target.value);
          }}
          onKeyDown={sendOnEnter}
        />
        <button
          type="submit"
          className="primary"
          aria-label="Send"
          disabled={sending || waiting || last === "working"}
        >
          <SendIcon />
        </button>
        {error && !sending && <p className="error">{error}</p>}
      </form>
      <p className="muted copilot-signed-in">Signed in as {handler.name}</p>
    </aside>
  );
}
