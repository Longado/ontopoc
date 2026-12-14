import React, { useState } from "react";
import { applyChatBoard, createBoard, proposeChatBoard, startChatBoard } from "./api.js";
import { BoardCards } from "./BoardsPage.jsx";
import { acceptPayload, editTilePayload, leftToDecide, markedTiles, proposalRows, proposePayload, queryMarked, refusedLines, saveBoardPayload, stateAfter, startPayload, tileReads } from "./boardChatModel.js";
import { useT } from "./i18n/index.js";

/** "Make this a board" on an answer: the answer's query is the first tile; each turn asks the model for changes, shows each one, and applies it only when the person
 *  accepts it. Save to Boards is the ordinary save of a private board; until then nothing is kept. */
export function BoardFromChat({ record }) {
  const t = useT();
  const [state, setState] = useState(null);
  const [turn, setTurn] = useState(null);   // the last turn's proposals: {rows, refused, reply_problem, calls, max_calls}
  const [decided, setDecided] = useState([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (work) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  const open = () => run(async () => setState(await startChatBoard(startPayload(record))));
  const ask = (e) => {
    e.preventDefault();
    return run(async () => {
      const body = await proposeChatBoard(proposePayload(state, message));
      setTurn({ rows: proposalRows(body), refused: refusedLines(body), problem: body.reply_problem, calls: body.calls, max: body.max_calls });
      setDecided([]);
      setMessage("");
    });
  };
  const accept = (row) => run(async () => {
    setState(stateAfter(state, await applyChatBoard(acceptPayload(state, row.proposal))));
    setDecided([...decided, row.n]);
  });
  const edit = (tile, caption) => {
    if (!caption.trim() || caption.trim() === tile.title) return null;
    return run(async () => setState(stateAfter(state, await applyChatBoard(editTilePayload(state, tile.id, caption)))));
  };
  const save = () => run(async () => {
    const saved = await createBoard(saveBoardPayload(state));
    window.location.hash = `#/boards/${saved.id}`;
  });
  if (!state) {
    return (
      <div className="board-chat">
        <button className="secondary" disabled={busy} onClick={open}>{busy ? t("boards.chat.starting") : t("boards.chat.make")}</button>
        {error && <p className="error" role="alert">{error}</p>}
      </div>
    );
  }
  const pending = turn ? leftToDecide(turn.rows, decided) : [];
  const marked = markedTiles(state);
  return (
    <section className="stack wide board-chat board-draft">
      <h2 className="section">{t("boards.chat.title")}</h2>
      <p className="muted small">{t("boards.chat.note")}</p>
      <h3 className="item-title">{state.title}</h3>
      {marked.length > 0 && <p className="muted small">{t("boards.chat.marked", { names: marked.join(t("ask.sep")) })}</p>}
      {state.preview && <BoardCards data={state.preview} />}
      <h3 className="item-title">{t("boards.chat.tiles")}</h3>
      <ul className="board-chat-tiles">
        {state.tiles.map((tile) => (
          <li key={`${tile.id}:${tile.title}`}>
            <input type="text" aria-label={t("boards.chat.caption", { name: tile.title })} defaultValue={tile.title} maxLength={40} disabled={busy} onBlur={(e) => edit(tile, e.target.value)} />
            {tile.model_written && <span className="bh-chip">{t("boards.chat.byAi")}</span>}
            {tile.query_text && <pre className="query-text">{tile.query_text}</pre>}
            {tile.query_text && queryMarked(state) && <span className="bh-chip">{t("boards.chat.queryByAi")}</span>}
            {tileReads(tile) && <p className="muted small">{t("boards.chat.reads", { reads: tileReads(tile) })}</p>}
          </li>
        ))}
      </ul>
      <form className="board-draft-form" onSubmit={ask}>
        <input type="text" aria-label={t("boards.chat.aria")} placeholder={t("boards.chat.placeholder")} value={message} maxLength={300} onChange={(e) => setMessage(e.target.value)} />
        <button className="secondary" type="submit" disabled={busy || !message.trim()}>{busy ? t("boards.chat.busy") : t("boards.chat.ask")}</button>
      </form>
      {turn && (
        <div className="board-chat-turn">
          {turn.problem && <p className="warn">{t("boards.chat.reply", { reason: turn.problem })}</p>}
          {!turn.problem && !turn.rows.length && !turn.refused.length && <p className="muted">{t("boards.chat.none")}</p>}
          {pending.length > 0 && <h3 className="item-title">{t("boards.chat.proposals")}</h3>}
          <ul>
            {pending.map((row) => (
              <li key={row.key}>
                <p>{row.text}{row.byAi && <span className="bh-chip">{t("boards.chat.byAi")}</span>}</p>
                {row.query && <pre className="query-text">{row.query}</pre>}
                {row.query && row.queryByAi && <span className="bh-chip">{t("boards.chat.queryByAi")}</span>}
                {row.reads && <p className="muted small">{t("boards.chat.reads", { reads: row.reads })}</p>}
                <button className="primary" disabled={busy} onClick={() => accept(row)}>{t("boards.chat.accept")}</button>
                <button className="plain" disabled={busy} onClick={() => setDecided([...decided, row.n])}>{t("boards.chat.skip")}</button>
              </li>
            ))}
          </ul>
          {turn.refused.length > 0 && (
            <div className="board-draft-dropped">
              <p className="small">{t("boards.chat.left")}</p>
              <ul>{turn.refused.map((reason, i) => <li key={i} className="muted">{reason}</li>)}</ul>
            </div>
          )}
          <p className="muted small">{t("boards.chat.calls", { calls: turn.calls, max: turn.max })}</p>
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <p>
        <button className="primary" disabled={busy} onClick={save}>{busy ? t("boards.chat.saving") : t("boards.chat.save")}</button>
        <button className="plain" disabled={busy} onClick={() => { setState(null); setTurn(null); }}>{t("boards.chat.discard")}</button>
      </p>
    </section>
  );
}
