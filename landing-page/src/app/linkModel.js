// Agent links (profile_links.py): a confirmed agent published to named people until a day, through a link. The service decides who may use one and checks
// every field; this shapes the Share section on an agent and the reader's view the link opens, and says what the service said.
import { t } from "./i18n/index.js";

const TOKEN = /^([1-9]\d{0,11})\.[A-Za-z0-9_-]+$/;

/** The address a reader opens: the token after the #, so the browser never sends it to the service (nor to a proxy's log). */
export const linkUrl = (token, where = window.location) => `${where.origin}${where.pathname}#/agent-link/${token}`;

/** The number of the link a token names (the part before the dot), or null. */
export function linkIdOf(token) {
  const found = TOKEN.exec(String(token ?? ""));
  return found ? Number(found[1]) : null;
}

/** The entry of the links shared with this person that a token names; null when there is none (not named, or no such link: the service says the same). */
export const sharedEntry = (listing, token) => (listing?.shared_with_me ?? []).find((l) => l.id === linkIdOf(token)) ?? null;

/** The body that publishes an agent to the people picked for so many days. */
export const publishPayload = (profile, readers, days) => ({ profile: profile.id, readers: [...new Set(readers.map(Number))], days: Number(days) });

/** The body that extends a link by so many days from now (its publisher or an admin). */
export const extendPayload = (link, days) => ({ link: link.id, days: Number(days) });

/** The body that revokes a link. */
export const revokePayload = (link) => ({ link: link.id });

/** A question asked through a link: the token names the agent, so no profile is sent with it; the chat's conversation goes with it (W5). */
export const linkAskPayload = (question, token, conversation) => ({ question, link: token, ...(conversation ? { conversation } : {}) });

const ORDER = { active: 0, waiting: 1, expired: 2, deleted: 3, revoked: 4 };

/** The links of one agent, the live ones first, newest first within each state. */
export const linksOf = (listing, profileId) => (listing?.links ?? []).filter((l) => l.profile === profileId)
  .sort((a, b) => (ORDER[a.state] ?? 9) - (ORDER[b.state] ?? 9) || b.id - a.id);

/** What the Share section says first: a link names who it is for, but the agent itself stays open to everyone who may ask. */
export const boundaryNote = () => t("profiles.share.notBoundary");

/** A link's state, in words. */
export const stateText = (state) => t(`profiles.link.state.${state}`);

/** Until when a link lasts, or when it ran out. */
export const expiryText = (link) => t(link.state === "expired" ? "profiles.link.expired" : "profiles.link.until", { date: String(link.expires_at ?? "").slice(0, 10) });

/** The line an answer through a link carries in its trace; "" without one. */
export const linkLine = (said) => (said?.id ? t("profiles.link.answer", { id: said.id }) : "");
