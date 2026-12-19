"""The one door every model call in the product goes through.

An agent here is one bounded judgement that code checks afterwards: it never calls another agent, and it decides nothing
that happens next, except that the question writer may plan up to 3 read-only queries in one call, which code checks, runs
in order and traces (ask_steps; it never writes or confirms anything). The definitions — what each one sees, what it hands back, how code checks it, what it may not do —
are in docs/AGENTS.md; this module keeps the part code has to enforce: the name a call goes out under, one record per
call, and telling a failed request from a reply that is not JSON.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ontology_poc_generator import heavy_work, model_ledger, model_text
from ontology_poc_generator.recognition import RecognitionError, model_failure_text

AGENTS = {
    'table_modeller': '表格建模员',
    'document_modeller': '文档建模员',
    'question_writer': '出题员',
    'variant_matcher': '名称对应员',
    'field_describer': '字段释义员',
    'org_mapper': '组织梳理员',
    'type_suggester': '对象类型建议员',
    'row_judge': '管道逐行判断员',
    'condition_parser': '条件解析员',
    'pipeline_planner': '管道编排员',
    'pipeline_explainer': '管道说明员',
    'rule_drafter': '规则起草员',
    'case_drafter': '用例起草员',
    'board_drafter': '看板起草员',
    'memory_writer': '记忆起草员',
}


@dataclass(frozen=True)
class Judgement:
    reply: object | None   # the parsed JSON; None when the request failed or the reply was not JSON
    model: str | None
    failure: str | None    # None, 'request', 'not_json', or 'blocked' (the call was not made: see `code`; never raised, every place answers it in its own words)
    message: str = ''
    content: str | None = None         # the reply's text when it was not JSON (a reply cut off mid-way can still be read up to the cut)
    finish_reason: str | None = None   # why the provider stopped ("length": at the output limit), when the gateway said
    usage: dict | None = None          # the provider's token counts, when the gateway said
    settings: dict | None = None       # the call's own max_tokens and reasoning: as the gateway says it sent them, else as asked
    status: int | None = None          # the HTTP status a blocked call goes out under: 503; None for a call that was made
    code: str | None = None            # why it was blocked: model_off, model_cap (the cap, or one actor's share of it), no_actor, ledger_unwritable

    @property
    def account_empty(self) -> bool:
        """The one failure of a request where trying again cannot help."""
        return self.failure == 'request' and 'HTTP Error 402' in self.message

    @property
    def stops(self) -> bool:
        """Where trying again cannot help: an empty account, or a call that was blocked (the next one would be too)."""
        return self.account_empty or self.failure == 'blocked'

    def said(self) -> str:
        """What to tell the person of a failed request or a blocked call: a block's own sentence (it says what to do), a request's as model_failure_text words it."""
        return self.message if self.failure == 'blocked' else model_failure_text(self.message)


def blocked_code(message) -> str | None:
    """The code (model_off, model_cap ...) of the block this thread last met when `message` is its sentence, else None: a refusal that went out with a block's own words
    carries the block's code in the answer."""
    found = getattr(_ASKED, 'blocked', None)
    return found[1] if found and found[0] == message else None


def blocked_refusal(exc: BaseException, judgement: 'Judgement') -> BaseException:
    """`exc`, a place's own refusal made from a blocked judgement, marked with the block's code (what the route does with the person's hourly ask depends on it: the
    off switch gives it back, the cap does not)."""
    exc.code = judgement.code
    return exc


def reads_images(gateway, agent: str | None = None) -> bool:
    """Whether the gateway's model reads images: a gateway that does not say reads none. `agent`: the place asking, whose chosen model (model_choice) is the
    one that would get them: a gateway that names `images_for` answers for it."""
    asked = getattr(gateway, 'images_for', None)
    if agent is not None and asked is not None:
        return asked(agent)
    return getattr(gateway, 'reads_images', False) is True


_ASKED = threading.local()   # n: the model calls this thread has sent; agent: the place of the call going out now


def calls_here() -> int:
    """How many model calls this thread has sent: a route compares it before and after its work to tell whether the model was asked (a refused ask is
    counted against the person's allowance only then)."""
    return getattr(_ASKED, 'n', 0)


def ask_model(gateway, agent: str, prompt_version: str, system_prompt: str, request: dict, timeout_seconds: float | None = None,
              max_tokens: int | None = None, reasoning: dict | None = None, images: list[dict] | None = None, sent: model_ledger.Sent | None = None) -> Judgement:
    """One judgement. `timeout_seconds`: this call's own limit on the model's answer, when it should not be the gateway's; `max_tokens`: this call's own
    limit on the reply's length, thinking included; `reasoning`: a cap on the thinking (the gateway sends it where it knows how); `images`: figures
    ([{id, mime, data}]) for a gateway that reads_images, never another. Each passed only when given; the log line and the judgement keep the settings
    the call went out with (of the images, their count).
    `sent` (model_ledger.Sent): which column names and what kind of content this call's request holds, as the site says; the record of the call is made from the request as
    built as well, so a name the site did not declare is recorded too. A gateway that records (the service's) is asked first (`reserve`): when nobody is known to be asking, or
    the record cannot be written, an admin turned the model off, or the month's cap (or the actor's share of it) is reached, the model is not called and the judgement is
    `failure='blocked'` (`status` 503 and a `code`; never counted as a call of this thread, never raised)."""
    label = AGENTS[agent]   # a call under a name nobody defined does not go out
    started = time.monotonic()
    if images and not reads_images(gateway, agent):
        raise ValueError('images for a model that reads none')
    asked = {k: v for k, v in (('max_tokens', max_tokens), ('reasoning', reasoning), ('images', len(images or ()))) if v}
    limits = {**({'timeout_seconds': timeout_seconds} if timeout_seconds else {}), **{k: v for k, v in asked.items() if k != 'images'},
              **({'images': images} if images else {})}
    user_prompt = json.dumps(request, ensure_ascii=False)
    estimate = len(system_prompt) + len(user_prompt) + (max_tokens or 8192) + 3000 * len(images or ())   # one token to a character: an upper bound for either language
    reserve = getattr(gateway, 'reserve', None)
    ticket = reserve(estimate) if reserve else None
    log = getattr(gateway, 'log_call', None)
    if ticket is not None and ticket.refusal is not None:   # nothing goes out; the refusal is a row of its own where one can be written
        judgement = Judgement(None, None, 'blocked', ticket.refusal.message, status=ticket.refusal.status, code=ticket.refusal.code)
        _ASKED.blocked = (ticket.refusal.message, ticket.refusal.code)   # the route that answers with this message adds its code (blocked_code)
        if log and ticket.refusal.outcome:
            log({'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'agent': agent, 'label': label, 'prompt_version': prompt_version, 'model': None,
                 'ms': int((time.monotonic() - started) * 1000), 'outcome': ticket.refusal.outcome, 'error': '',
                 'ledger': {'ticket': ticket, 'sent': None, 'kinds': [], 'error_code': ticket.refusal.code}})
        return judgement
    _ASKED.n = calls_here() + 1
    raised = None
    heavy_work.before_model()   # a slot a read of this request took is not held while the model answers
    _ASKED.agent = agent   # the gateway uses the model an admin chose for this place (model_choice)
    try:
        try:
            completion = gateway.complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)
        finally:
            _ASKED.agent = None
    except RecognitionError as exc:
        judgement = Judgement(None, None, 'request', str(exc), finish_reason=getattr(exc, 'finish_reason', None), usage=getattr(exc, 'usage', None),
                              settings=_settings(getattr(exc, 'sent', None), asked))
    except BaseException as exc:   # a gateway that raises something else (a timeout, a broken connection): its hold is settled at nothing, as a request that failed, and the error goes on as before
        raised = exc
        judgement = Judgement(None, None, 'request', 'timed out' if isinstance(exc, TimeoutError) else type(exc).__name__, settings=_settings(None, asked))   # a name, never the error's own words
    else:
        said = {'finish_reason': getattr(completion, 'finish_reason', None), 'usage': getattr(completion, 'usage', None),
                'settings': _settings(getattr(completion, 'sent', None), asked)}
        try:
            try:
                reply = json.loads(completion.content)
                if _depth(reply) > MAX_JSON_DEPTH:
                    raise ValueError('model response nests too deep')
                json.dumps(reply, ensure_ascii=False).encode('utf-8')   # a lone surrogate ("\\ud800") parses, but no answer that echoes it can be sent
                judgement = Judgement(reply, completion.model, None, **said)
            except (ValueError, UnicodeError, RecursionError):   # UnicodeEncodeError is a ValueError; RecursionError: nested past what the parser can walk
                judgement = Judgement(None, completion.model, 'not_json', 'model response is not JSON', content=completion.content, **said)
        except BaseException as exc:   # a reply the door cannot read (no content, no model): the model was called, so it is settled as a failed request at what usage says, and the error goes on
            raised = exc
            judgement = Judgement(None, None, 'request', type(exc).__name__, **said)
        if model_text.ENABLED and raised is None:   # tests only: mark what the model wrote, for the exits to look for (model_text.py)
            model_text.note(judgement.reply, system_prompt, request)
    if log:
        record = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'agent': agent, 'label': label,
                  'prompt_version': prompt_version, 'model': judgement.model, 'ms': int((time.monotonic() - started) * 1000),
                  'outcome': judgement.failure or 'ok', 'error': judgement.message[:200],
                  **{k: v for k, v in (('settings', judgement.settings), ('finish_reason', judgement.finish_reason), ('usage', judgement.usage)) if v is not None}}
        if ticket is not None:   # the record of the call: its code, never the provider's words, and the columns the built request holds
            sent_json, kinds = model_ledger.canonical((sent or model_ledger.NONE).plus('images') if images else sent, model_ledger.names_in(request), model_ledger.kinds_in(request))   # figures go as images, beside the request
            record['ledger'] = {'ticket': ticket, 'sent': sent_json, 'kinds': kinds, 'error_code': model_ledger.error_code(judgement.failure, judgement.message)}
        if raised is None:
            log(record)
        else:
            try:
                log(record)
            except Exception:   # the error that is going on is the one to show
                pass
    if raised is not None:
        raise raised
    return judgement   # the log line never holds the body itself


MAX_JSON_DEPTH = 64   # a reply nested deeper is read as not JSON: no agent's answer needs more, and every later walk of it (the checks, the D-1 marks) recurses


def _depth(value) -> int:
    """How deep a parsed reply nests (a scalar 0, [] or {} 1), walked without recursion; stops counting once past MAX_JSON_DEPTH."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        node, depth = stack.pop()
        children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else None
        if children is None:
            continue
        deepest = max(deepest, depth)
        if deepest > MAX_JSON_DEPTH:
            return deepest
        stack.extend((child, depth + 1) for child in children)
    return deepest


def text_depth(text: str | None) -> int:
    """How deep the brackets of a reply's text nest, strings skipped, read without parsing: a reply cut off mid-way has no parse to measure."""
    deepest = depth = 0
    quoted = escaped = False
    for ch in text or '':
        if quoted:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif ch in ']}':
            depth -= 1
    return deepest


def _settings(sent: dict | None, asked: dict) -> dict | None:
    """What a call went out with: what the gateway says it sent, else what was asked of it; None when neither."""
    return (sent if sent is not None else asked) or None


MODEL_NAME_MAX = 100   # characters of the model name a provider sent that are kept and shown
KEEP_LINES = 5000   # lines of the call log kept: the newest; older ones go at the next prune


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def tokens_of(usage) -> tuple[int | None, int | None]:
    """(tokens in, tokens out) from a provider's usage object, None for one it does not give."""
    if not isinstance(usage, dict):
        return None, None
    return (_count(usage.get('prompt_tokens', usage.get('input_tokens'))), _count(usage.get('completion_tokens', usage.get('output_tokens'))))


class LoggedGateway:
    """The service's gateway: the same calls, each one recorded: when, which agent, prompt version, model, time, outcome, the provider's token counts and the cost
    estimate at the operator's prices (EIP_MODEL_PRICE_IN/OUT per million tokens; null when none were given), appended as a line to a local file that is cut back to its newest
    KEEP_LINES lines now and then. With a `ledger` (the service's) each call is also a row in the workspace file with who asked and which columns went out (model_ledger), the door
    asks `reserve` first, and the Model page reads the rows. A record holds no prompt, reply, user text or key."""

    def __init__(self, gateway, path: Path, price_in: float | None = None, price_out: float | None = None, keep: int = KEEP_LINES, ledger: model_ledger.Ledger | None = None):
        self._gateway, self._path, self._lock = gateway, path, threading.Lock()
        self.ledger = ledger   # the record in the workspace file (model_ledger); with it every call is also a row of the workspace file, and the Model page reads the rows
        self.price_in, self.price_out, self._keep = price_in, price_out, keep
        self.models: list[dict] = []   # the list an admin may choose from (model_choice.parse_models); empty: the one model
        self._choice: dict[str, str] = {}   # place -> the model chosen for it
        self._lines = None   # counted at the first write

    @property
    def model(self) -> str | None:
        return getattr(self._gateway, 'model', None)

    @property
    def provider(self) -> str | None:
        return getattr(self._gateway, 'provider', None)

    @property
    def reads_images(self) -> bool:
        return reads_images(self._gateway)

    def chosen(self, agent: str | None) -> str | None:
        """The model an admin chose for this place, when it is still in the list and is not the default; else None: the default answers."""
        name = self._choice.get(agent) if agent else None
        return name if name and name != self.model and any(m['name'] == name for m in self.models) else None

    def entry(self, name: str | None) -> dict | None:
        return next((m for m in self.models if m['name'] == name), None)

    def images_for(self, agent: str) -> bool:
        """Whether the model that would answer at this place reads images: the default as the service was told; a chosen one only when its entry says so."""
        name = self.chosen(agent)
        return reads_images(self._gateway) if name is None else (self.entry(name) or {}).get('images') is True

    def prices_for(self, name: str | None) -> tuple[float | None, float | None]:
        """The prices of the model that answered: the default's are the operator's (EIP_MODEL_PRICE_IN/OUT, else its own entry's); a chosen one's are its entry's
        own, and none otherwise: never the default's."""
        if name is None:
            if self.price_in is not None and self.price_out is not None:
                return self.price_in, self.price_out
            own = self.entry(self.model) or {}
            return own.get('price_in'), own.get('price_out')
        own = self.entry(name) or {}
        return own.get('price_in'), own.get('price_out')

    def set_choice(self, place: str, model: str | None) -> None:
        if model:
            self._choice[place] = model
        else:
            self._choice.pop(place, None)

    def set_choices(self, choices: dict[str, str]) -> None:
        self._choice = dict(choices)

    def complete_json(self, *, system_prompt: str, user_prompt: str, **limits):
        inner, name = self._gateway, self.chosen(getattr(_ASKED, 'agent', None))
        if name and hasattr(inner, 'with_model'):   # the same provider and key, another model name
            inner = inner.with_model(name)
        else:
            name = None
        _ASKED.used = name   # the model name this call goes out under, for its cost (log_call)
        return inner.complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)

    def cost(self, tokens_in: int | None, tokens_out: int | None, model: str | None = None) -> float | None:
        """The estimate in the operator's currency at the prices of the model that answered (None: the default), None without both prices or without the counts:
        nothing is guessed, and a chosen model with no price of its own is never costed at the default's."""
        price_in, price_out = self.prices_for(model)
        if None in (price_in, price_out, tokens_in, tokens_out):
            return None
        return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)

    def reserve(self, estimate: int):
        """Before a call (agent_harness.ask_model): the actor and the record, or the reason the call is refused. None without a ledger."""
        return None if self.ledger is None else self.ledger.reserve(estimate)

    def log_call(self, record: dict) -> None:
        tokens_in, tokens_out = tokens_of(record.get('usage'))
        if isinstance(record.get('model'), str):
            record = {**record, 'model': record['model'][:MODEL_NAME_MAX]}
        used = getattr(_ASKED, 'used', None)
        _ASKED.used = None
        cost = self.cost(tokens_in, tokens_out, used)
        if self.ledger is not None:
            self._settle(record, tokens_in, tokens_out, cost, used)
        record = {**{k: v for k, v in record.items() if k != 'ledger'}, 'tokens_in': tokens_in, 'tokens_out': tokens_out, 'cost': cost}   # the call file's line is as it was: nothing of the record in it
        line = json.dumps(record, ensure_ascii=False) + '\n'
        with self._lock:   # three builds run side by side; their lines must not interleave
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._lines is None:
                self._lines = self._line_count()
            with self._path.open('a', encoding='utf-8') as f:
                f.write(line)
            self._lines += 1
            if self._lines > self._keep + max(1, self._keep // 10):
                self._prune()

    def _settle(self, record: dict, tokens_in, tokens_out, cost, used) -> None:
        """The call as a row. A write that fails now (the call has gone out) is counted and said, and the answer stands."""
        info = record.get('ledger') or {}
        ticket = info.get('ticket')
        try:
            if ticket is None:   # a wrapper that did not ask first: who is known now, the columns are not
                found, (job_kind, job_id) = model_ledger.who_is(self.ledger.sign_in), model_ledger.current_job()
                ticket = model_ledger.Ticket(found, job_kind, job_id, 0)
            price_in, price_out = self.prices_for(used)
            self.ledger.settle(ticket, surface=record['agent'], outcome=record['outcome'], model=record.get('model'), prompt_version=record.get('prompt_version'), ms=record.get('ms'),
                               tokens_in=tokens_in, tokens_out=tokens_out, cost=cost, price_in=price_in, price_out=price_out, error_code=info.get('error_code'),
                               sent_json=info.get('sent'), kinds=info.get('kinds') or ())
        except Exception as exc:
            self.ledger.failed(exc)

    def _line_count(self) -> int:
        try:
            with self._path.open('rb') as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def _prune(self) -> None:
        try:
            kept = self._path.read_text(encoding='utf-8').split('\n')[:-1][-self._keep:]
            tmp = self._path.with_name(self._path.name + '.tmp')
            tmp.write_text(''.join(line + '\n' for line in kept), encoding='utf-8')
            tmp.replace(self._path)
            self._lines = len(kept)
        except OSError:
            pass   # the next write tries again

    def records(self) -> list[dict]:
        """Every call kept, oldest first (the newest KEEP_LINES from the record's table when there is one); a line of the file that does not read is left out."""
        if self.ledger is not None:
            return self.ledger.records(self._keep)
        with self._lock:
            try:
                text = self._path.read_text(encoding='utf-8')
            except OSError:
                return []
        found = []
        for line in text.split('\n'):   # newlines only: splitlines also cuts at U+2028, U+2029 and U+0085, which a JSON line may hold
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                found.append(record)
        return found
