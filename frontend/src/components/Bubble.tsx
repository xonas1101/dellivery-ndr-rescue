import { formatTimeIST, langTag } from "@/lib/format";
import type { Message } from "@/lib/types";

const WHO: Record<Message["role"], string> = {
  customer: "Customer",
  agent: "Agent",
  ops: "Ops",
  system: "System note",
};

/**
 * One message. Customer on the left; agent and ops on the right (they speak for Dellivery),
 * ops marked in violet with the person's name so the desk always sees who said what.
 * `lang` is set per message so screen readers and font fallback use the right script.
 */
export function Bubble({ message, highlighted = false }: { message: Message; highlighted?: boolean }) {
  const { role } = message;
  if (role === "system") {
    return (
      <li className="note" id={`m-${message.id}`}>
        <span>{message.text}</span> <time dateTime={message.created_at}>{formatTimeIST(message.created_at)}</time>
      </li>
    );
  }
  const who = role === "ops" && message.author ? `${message.author}, ops` : WHO[role];
  return (
    <li className={`bubble bubble--${role} ${highlighted ? "is-highlighted" : ""}`} id={`m-${message.id}`} tabIndex={-1}>
      <span className="bubble__who">{who}</span>
      <p className="bubble__text" lang={langTag(message.language)}>
        {message.text}
      </p>
      <time className="bubble__time" dateTime={message.created_at}>
        {formatTimeIST(message.created_at)}
      </time>
    </li>
  );
}
