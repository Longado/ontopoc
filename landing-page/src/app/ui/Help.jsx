import React, { useId, useState } from "react";
import { t } from "../i18n/index.js";

/** Escape on an open help closes only the help: the key is kept from reaching a dialog around it (a modal <dialog> would close and drop what was typed). */
function helpEscape(open, event, onToggle) {
  if (!open || event.key !== "Escape") return;
  event.preventDefault();
  event.stopPropagation();
  onToggle(false);
}

/** The "?" button: a native button, so Tab reaches it and Enter or Space opens it; Escape closes it; `aria-expanded` says whether the text is showing. */
export function HelpButton({ open, onToggle, topic, controls }) {
  return (
    <button type="button" className="help help-btn" aria-expanded={open} aria-controls={open ? controls : undefined}
      aria-label={t("ui.help.aria", { topic })} title={t("ui.help.aria", { topic })}
      onClick={() => onToggle(!open)} onKeyDown={(e) => helpEscape(open, e, onToggle)}>
      ?
    </button>
  );
}

/** The help text, shown inline under the line that holds the button; nothing is rendered while it is closed. */
export function HelpPanel({ open, id, children }) {
  return open ? <div id={id} className="help-body">{children}</div> : null;
}

/** State for a "?" that sits away from its text (as in the page header): returns the button and the panel to place apart. */
export function useHelp(topic, defaultOpen = false) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return {
    button: <HelpButton open={open} onToggle={setOpen} topic={topic} controls={id} />,
    panel: (children) => <HelpPanel open={open} id={id}>{children}</HelpPanel>,
  };
}

/** Help one click away: `head` (a heading, a button, a short line) with a "?" after it; the text (children) opens under them.
 * `topic` names what the help is about, for the button's label; `rowClass` adds a class to the line (e.g. "inline" under a download button). */
export function Help({ head, topic, defaultOpen = false, rowClass = "", children }) {
  const help = useHelp(topic, defaultOpen);
  return (
    <div>
      <div className={`help-row ${rowClass}`.trim()}>{head}{help.button}</div>
      {help.panel(children)}
    </div>
  );
}
