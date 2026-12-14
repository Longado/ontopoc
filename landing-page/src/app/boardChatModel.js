// A board made from the chat: the words and the requests of each turn as plain functions, so they can be tested without a browser.
// The board travels with the page: every turn sends what it holds (spec, title, marked) and the service checks it again under the person's own access.
import { t } from "./i18n/index.js";
import { applyPayload } from "./boardModel.js";

/** Whether "Make this a board" is offered on an answer: a kept answer of a person who may build, with a query a board can hold. */
export const canMakeBoard = (record, mayBuild) => Boolean(mayBuild && record && Number.isInteger(record.id) && ["answered", "no_data"].includes(record.status)
  && typeof record.query_text === "string" && record.query_text.trim() && !record.withheld);

/** POST .../dashboards/chat/start: which answer to start from. */
export const startPayload = (record) => ({ question_id: record.id });

/** The board as the chat holds it. */
export const carry = (state) => ({ spec: state.spec, title: state.title, marked: state.marked });

/** A turn: what the person wants changed, with the board as it stands. */
export const proposePayload = (state, message) => ({ ...carry(state), message: message.trim() });

/** Accepting one proposed change: the change as the service listed it (it says the model proposed it). */
export const acceptPayload = (state, proposal) => ({ ...carry(state), change: proposal.change });

/** The person's own edit of a tile's caption: no from_model, so the model's mark comes off that caption. */
export const editTilePayload = (state, tile, caption) => ({ ...carry(state), change: { op: "rename_tile", tile, caption: caption.trim() } });

/** The proposals of a turn as rows: code's sentence, whether it quotes the model, the query code reads the tile as and what it reads. */
export const proposalRows = (body) => (body?.proposals ?? []).map((p) => ({
  key: `p${p.n}`, n: p.n, text: p.summary, byAi: Boolean(p.caption || p.title), query: p.query_text ?? "", queryByAi: p.query_model_written === true,
  reads: p.sources ? `${p.sources.types.join(", ")}: ${p.sources.properties.join(", ")}` : "", proposal: p,
}));

/** What was left out, each as code's one sentence (it names nothing the person may not read). */
export const refusedLines = (body) => (body?.refused ?? []).map((r) => r.reason);

/** The proposals not yet accepted or skipped. */
export const leftToDecide = (proposals, decided) => proposals.filter((p) => !decided.includes(p.n));

/** The captions the model wrote and no person has edited, the board's own name first. */
export const markedTiles = (state) => [...(state.title_model_written ? [state.title] : []), ...(state.tiles ?? []).filter((x) => x.model_written).map((x) => x.title)];

/** The state to show after a turn: what the service gave, or the board as it was when the service refused. */
export const stateAfter = (state, next) => next ?? state;

/** Save to Boards: the ordinary save of a private board, by the person who presses it. */
export const saveBoardPayload = (state) => applyPayload(state);

/** What each tile of a saved board reads, as rows for the Boards page. */
export const sourceRows = (body) => (body?.sources ?? []).map((s) => ({ key: s.id, title: s.title, query: s.query_text, types: s.types.join(", "), properties: s.properties.join(", ") }));

/** The page's name for a kept mark. */
export const markText = () => t("boards.chat.byAi");

/** What a tile reads, as one line: nothing for a tile this person cannot read, or one that came without sources (a text tile). */
export const tileReads = (tile) => (!tile || tile.unreadable || !tile.sources ? "" : `${tile.sources.types.join(", ")}: ${tile.sources.properties.join(", ")}`);

/** Whether the board's queries hold a value the model may have written, so the page shows the AI mark on them until the person has accepted and saved. */
export const queryMarked = (state) => state?.query_model_written === true;
