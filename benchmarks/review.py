"""One HTML page on which a person can follow every result from the input to the score, and judge it."""

from __future__ import annotations

import html
import re
import sqlite3

import yaml

from benchmarks.cases import Case, Prediction
from benchmarks.score import AREAS, Score, _element, flat, outcome
from ontyvia.ai.discovery import squash

E = html.escape
STEPS = {
    "search_ontology": "Looked for concepts that already exist",
    "extract_from_document": "Had the model read a document",
    "analyze_assets": "Read the structure of tables (without the model)",
    "converge": "Merged everything into one draft",
    "create_proposal": "Created the proposal for reviewers",
    "revise_definition": "Corrected a definition",
}


def describe(claim: tuple) -> str:
    kind, name, *rest = claim
    return f"{kind} {name}{': ' + ', '.join(map(str, rest)) if rest else ''}"


def explain(claim: tuple, word: str) -> str:
    """A missed or invented claim as a sentence."""
    kind, name, *rest = claim
    name = name.replace("+", "")
    value = (", ".join(rest[0]) if rest and isinstance(rest[0], tuple) else " ".join(map(str, rest))).replace("+", "")
    if kind in ("object", "relationship", "rule", "action", "property"):
        return f"{name} is missing" if word == "missed" else f"{name} is not expected"
    if kind == "invalid":
        return f"{name} could not be published: {value}"
    if kind == "evidence":
        return "no evidence that fits" if word == "missed" else f"evidence that does not fit: “{value}”"
    if kind == "permission":
        return (f"nothing says that only this role may do it: {value}" if word == "missed"
                else f"the input does not limit {name} to this role: {value}")
    side = "expected" if word == "missed" else "found"
    return f"{side} {({'values': 'allowed values', 'identity': 'business key'}).get(kind, kind)} of {name}: {value}"


def sketch(kind: str, d: dict) -> str:
    """A definition in a few words, as HTML."""
    if kind == "objectType":
        props = "".join(f"<li><b>{E(n)}</b>: {E(p.get('type', 'string'))}"
                        f"{' [' + E(', '.join(p['values'])) + ']' if p.get('values') else ''}</li>"
                        for n, p in d.get("properties", {}).items())
        event = "Event. " if d.get("kind") == "event" else ""
        return f"{event}Key: {E(', '.join(d.get('identity', [])) or 'none')}<ul>{props}</ul>"
    if kind == "relationshipType":
        s, t = (d[k].rpartition(".")[2] for k in ("source", "target"))
        return (f"{E(s)} → {E(t)}<ul><li>one {E(s)} has <b>{E(d.get('targetCardinality', '0..n'))}</b> {E(t)}</li>"
                f"<li>one {E(t)} has <b>{E(d.get('sourceCardinality', '0..n'))}</b> {E(s)}</li></ul>")
    if kind == "rule":
        params = ", ".join(f"{n}: {t}" for n, t in d.get("parameters", {}).items())
        return f"<code>{E(d.get('condition', ''))}</code><br><small>for {E(params)}</small>"
    parts = [("Input", ", ".join(d.get("parameters", {}))),
             ("Checks", ", ".join(p["rule"] for p in d.get("preconditions", []))),
             ("Effect", ", ".join(" ".join(f"{k} {v}" for k, v in e.items() if k != "properties")
                                  for e in d.get("effects", [])))]
    return "<br>".join(f"{k}: {E(v or 'none')}" for k, v in parts)


def table(head: list[str], rows: list[list[str]], cls="") -> str:
    """Cells are HTML already."""
    return (f"<div class=scroll><table class='{cls}'><thead><tr>{''.join(f'<th>{h}</th>' for h in head)}</tr></thead><tbody>"
            + "".join(f"<tr>{''.join(f'<td>{c}</td>' for c in r)}</tr>" for r in rows) + "</tbody></table></div>")


def bullets(items) -> str:
    items = list(items)
    return f"<ul>{''.join(f'<li>{i}</li>' for i in items)}</ul>" if items else "<p class=soft>None</p>"


def fold(title: str, body: str, opened=False) -> str:
    return f"<details{' open' if opened else ''}><summary>{title}</summary>{body}</details>"


# ---------------------------------------------------------------- 1. input

def documents(case: Case) -> dict[str, str]:
    return {p.name: re.sub(r"^---\n.*?\n---\n", "", p.read_text(), flags=re.S)
            for p in sorted(case.folder.glob("documents/*.md"))}


def marked(text: str, phrases: list[str]) -> str:
    """The text with the passages that the answer key relies on."""
    out = E(text)
    for phrase in sorted({E(p) for p in phrases}, key=len, reverse=True):
        pattern = r"\s+".join(re.escape(w) for w in phrase.split())
        out = re.sub(rf"(?<!<mark>)({pattern})(?![^<]*</mark>)", r"<mark>\1</mark>", out, flags=re.I)
    return out


def input_section(case: Case) -> str:
    phrases = [a for accepted in (case.key.get("evidence") or {}).values() for a in accepted if not a.startswith("data:")]
    out = [fold(f"Document: {E(name)}", f"<pre>{marked(text, phrases)}</pre>", True)
           for name, text in documents(case).items()]
    if (case.folder / "data.sql").exists():
        db = sqlite3.connect(":memory:")
        db.executescript((case.folder / "data.sql").read_text())
        for name in case.info.get("assets", []):
            cursor = db.execute(f'SELECT * FROM "{name}"')
            links = {r[3]: f"{r[2]}.{r[4]}" for r in db.execute(f'PRAGMA foreign_key_list("{name}")')}
            keys = {r[1] for r in db.execute(f'PRAGMA table_info("{name}")') if r[5]}
            head = [E(c[0]) + (" <small>key</small>" if c[0] in keys else "")
                    + (f" <small>→ {E(links[c[0]])}</small>" if c[0] in links else "") for c in cursor.description]
            rows = [["<i>empty</i>" if v is None else E(str(v)) for v in r] for r in cursor]
            out.append(fold(f"Table: {E(name)}, {len(rows)} rows", table(head, rows), True))
        db.close()
    known = [f"<b>{E(q)}</b>: {E(d.description)}" for n in case.baseline for k, name, d in n.elements()
             if k in ("objectType", "interface") for q in [f"{n.namespace}.{name}"]]
    if known:
        out.append(fold(f"Concepts that already exist ({len(known)})", bullets(known)))
    return "".join(out)


# ---------------------------------------------------------------- 2. what was read

def quote_note(quote: str, text: str) -> str:
    quote = squash(quote or "")
    if len(quote) >= 8 and quote in squash(text):
        return f"<span class=ok>quote found in the document</span><br><q>{E(quote)}</q>"
    return ("<span class=bad>quote is not in the document, so it does not count</span><br><q>" + E(quote) + "</q>"
            if quote else "<span class=bad>no quote given</span>")


def reading_section(case: Case, p: Prediction) -> str:
    out, texts = [], documents(case)
    for x in p.trace.get("extractions", []):
        data, text, rows = x["data"], texts.get(x["document"], ""), []
        if "contradictions" in data:
            pairs = [f"<q>{E(c['firstQuote'])}</q> ({E(c['firstSource'])}) against <q>{E(c['secondQuote'])}</q> "
                     f"({E(c['secondSource'])})" for c in data["contradictions"]]
            out.append(fold(f"Documents compared with each other, by the model: {len(pairs)} contradictions", bullets(pairs)))
            continue
        for o in data.get("objects", []):
            props = {q["name"]: q for q in o.get("properties", [])}
            rows.append(["object", E(o["name"]), sketch("objectType", o | {"properties": props}), quote_note(o["quote"], text)])
        for r in data.get("relationships", []):
            rows.append(["relationship", E(r["name"]), sketch("relationshipType", r | {
                "targetCardinality": r["targetsForOneSource"], "sourceCardinality": r["sourcesForOneTarget"]}),
                quote_note(r["quote"], text)])
        for r in data.get("rules", []):
            condition = r | {"parameters": {q["name"]: q["type"] for q in r["parameters"]}}
            body = sketch("rule", condition) if r["condition"] else "<i>could not be written as a condition</i>"
            rows.append(["rule", E(r["name"]), f"{E(r['description'])}<br>{body}", quote_note(r["quote"], text)])
        for a in data.get("actions", []):
            body = {"parameters": {q["name"]: q for q in a["parameters"]},
                    "preconditions": [{"rule": q} for q in a["preconditions"]],
                    "effects": [{e["change"]: e["target"]} for e in a["effects"]]}
            rows.append(["action", E(a["name"]), sketch("actionType", body), quote_note(a["quote"], text)])
            if who := a.get("performedBy"):
                rows.append(["permission", E(a["name"]), f"{'Only ' if a['nobodyElse'] else ''}{E(', '.join(who))}",
                             quote_note(a["performerQuote"], text)])
        questions = data.get("openQuestions", [])
        out.append(fold(f"From {E(x['document'])}, by the model: {len(rows)} findings, {len(questions)} questions",
                        table(["Kind", "Name", "What the model returned", "Check by Ontyvia"], rows)
                        + "<h4>Questions the model raised</h4>" + bullets(map(E, questions))))
    rows = [[E(f["asset"]), "object" if f["kind"] == "objectType" else "relationship", E(f["name"]),
             sketch(f["kind"], f["definition"]), "<br>".join(map(E, f["notes"]))] for f in p.trace.get("tables", [])]
    if rows:
        out.append(fold(f"From the tables, by Ontyvia without the model: {len(rows)} findings",
                        table(["Table", "Kind", "Name", "What Ontyvia derived", "Based on"], rows)))
    return "".join(out) or "<p class=soft>Nothing was read.</p>"


# ---------------------------------------------------------------- 3. what Ontyvia did

def steps_section(p: Prediction) -> str:
    rows = []
    for i, s in enumerate(p.trace.get("steps", []), 1):
        r, tool = s["result"], s["tool"]
        if s["failed"]:
            text = f"<span class=bad>Refused:</span> {E(r.get('message', ''))}"
        elif tool == "search_ontology":
            text = "Closest: " + E(", ".join(x["key"].rpartition(".")[2] for x in r[:5]) or "nothing")
        elif tool in ("extract_from_document", "analyze_assets"):
            text = E(", ".join(x["name"] for x in r["found"]) or "nothing found")
        elif tool == "converge":
            text = E(f"{len(r['definitions'])} definitions kept, {len(r['leftOut'])} left out")
        else:
            text = E(f"Status: {r.get('status')}, {len(r.get('issues', []))} issues")
        about = s["input"].get("document") or s["input"].get("query") or ", ".join(s["input"].get("assets", [])) or (
            s["input"].get("name") or "")
        rows.append([str(i), STEPS.get(tool, E(tool)), E(str(about)), text])
    questions = p.trace.get("questions", [])
    left_out = [q for q in questions if "was left out because" in q]
    reused = [f"<b>{E(k)}</b> is the existing <b>{E(v)}</b>, so it was not defined again"
              for k, v in p.trace.get("reused", {}).items()]
    assumed = [f"<b>{E(k)}</b>: {E(a)}" for k, v in p.trace.get("assumptions", {}).items() for a in v]
    return (table(["", "Step", "About", "Outcome"], rows) + "<h4>Existing concepts that were reused</h4>" + bullets(reused)
            + "<h4>Left out, because the definition was not valid</h4>" + bullets(map(E, left_out))
            + "<h4>Assumptions Ontyvia states with its definitions</h4>" + bullets(assumed)
            + "<h4>Open questions for the reviewers</h4>" + bullets(E(q) for q in questions if q not in left_out))


# ---------------------------------------------------------------- 4. result and score

def verdicts(case: Case, p: Prediction, s: Score) -> tuple[list, list, list]:
    """Rows for expected elements, for conflicts and questions, and for elements nobody expected."""
    n, claims = s.names, {}
    for area, x in s.areas.items():
        for word in ("right", "missed", "invented"):
            for c in getattr(x, word):
                claims.setdefault(c[1].split(".")[0] if c[0] != "question" else c, []).append((area, word, c))
    back = {}  # expected name -> predicted name
    for name in [*n.objects, *n.relationships, *n.actions]:
        back[_element(n, name)[0]] = name
    back |= {v: k for k, v in s.rules.items()}
    support = {}
    for e in p.evidence:
        if e["current"] and e["stance"] == "supports":
            support.setdefault(e["element"].removeprefix(case.namespace + "."), []).append(e)

    def proof(name):
        return "<br>".join(f"<small>{E(e['source'])}</small> <q>{E(e['excerpt'][:220])}</q>" for e in support.get(name, [])[:3])

    expected, extra, used = [], [], set()
    for kind, label in (("objectType", "Object"), ("relationshipType", "Relationship"), ("rule", "Rule"), ("actionType", "Action")):
        found = n.own(n.pred, kind)
        for name, d in n.own(n.gold, kind).items():
            mine = [c for c in claims.get(name, []) if c[0] != AREAS[3]]
            if not mine:
                continue  # existed before and has not changed
            mistakes = [explain(c, w) for _, w, c in mine if w != "right"]
            near = s.near.get(name)
            got = back.get(name) or (near[0] if near else None)
            used.add((kind, got))
            state = "right" if not mistakes else "missed" if not any(w == "right" for _, w, _ in mine) else "partly"
            if state == "missed" and got not in found:
                mistakes = ["Ontyvia did not propose it"]
            proposed = f"<b>{E(got)}</b><br>{sketch(kind, found[got].dump())}" if got in found else "<i>nothing</i>"
            if kind == "rule" and got:
                proposed += table(["Situation", "Expected", "Got"], [
                    [f"<small>{E(yaml.safe_dump(x['given'], default_flow_style=True, width=1000, sort_keys=False).strip())}"
                     "</small>", E(x["expect"]), f"<span class={'ok' if o == x['expect'] else 'bad'}>{E(o)}</span>"]
                    for x in case.key["scenarios"][name] for o in [outcome(n, n.pred, got, x["given"])]])
            basis = "<br>".join(f"table {E(a[5:])}" if a.startswith("data:") else f"<q>{E(a)}</q>"
                                for a in case.key["evidence"].get(name, []))
            expected.append((state, f"{label} {name}", [
                f"<b>{E(name)}</b> <small>{label}</small><br>{sketch(kind, d.dump())}", basis, proposed, proof(got),
                bullets(map(E, mistakes)) if mistakes else ""]))
        before = {x for b in case.baseline if b.namespace == case.namespace for k, x, _ in b.elements() if k == kind}
        known = set(n.objects) | set(n.relationships) | set(n.actions) | set(s.rules) | before
        for name in found:
            if name in known or (kind, name) in used:
                continue
            counted = any(w == "invented" and (c[1] == f"+{name}" or c[-1] == name) for cs in claims.values() for _, w, c in cs)
            extra.append(("invented" if counted else "fine", f"Extra {label.lower()} {name}", [
                f"<b>{E(name)}</b> <small>{label}</small><br>{sketch(kind, found[name].dump())}", proof(name),
                "Counts as invented" if counted else "Costs nothing: the input supports it as well"]))
    points = []
    for word, state in (("right", "right"), ("missed", "missed"), ("invented", "invented")):
        for c in getattr(s.areas[AREAS[3]], word):
            if c[0] == "conflict":
                what = f"Conflict between sources about <b>{E(c[1].replace('+', ''))}</b>"
                how = "; ".join(f"{e['source']}: {e['excerpt'][:200]}" for e in p.evidence if e["stance"] == "contradicts"
                                and e["current"] and _element(n, e["element"].rpartition(".")[2])[0] == c[1].split(".")[0])
            else:
                what = f"Question to raise: {E(c[1])}"
                wanted = next(q["mentions"] for q in case.key["questions"] if q["about"] == c[1])
                how = next((r for m in wanted for r in p.remarks if all(flat(str(x)) in flat(r) for x in m)), "")
            points.append((state, f"{c[0].capitalize()} {c[1]}", [what, E(how) or "<i>nothing</i>"]))
    return expected, points, extra


BADGE = {"right": "ok", "fine": "ok", "partly": "warn", "missed": "bad", "invented": "bad"}
WORD = {"right": "Right", "partly": "Partly right", "missed": "Missed", "invented": "Invented", "fine": "Accepted extra"}


def judged(head, rows, key) -> str:
    """Rows with a verdict in front and a place for the reviewer's own judgment at the end."""
    body = "".join(
        f"<tr data-id='{E(f'{key}|{name}', True)}'><td><span class='tag {BADGE[state]}'>{WORD[state]}</span></td>"
        + "".join(f"<td>{c}</td>" for c in cells)
        + f"<td class=judge><select aria-label='Your judgment of {E(name, True)}'><option value=''>–</option><option>Agree</option>"
          f"<option>Expected answer is wrong</option><option>Verdict is wrong</option><option>Not sure</option></select>"
          f"<input aria-label='Comment on {E(name, True)}' placeholder='Comment'></td></tr>" for state, name, cells in rows)
    return (f"<div class=scroll><table class=result><thead><tr><th>Verdict</th>{''.join(f'<th>{h}</th>' for h in head)}"
            f"<th>Your judgment</th></tr></thead><tbody>{body}</tbody></table></div>")


def result_section(case: Case, p: Prediction, s: Score, key: str) -> str:
    expected, points, extra = verdicts(case, p, s)
    out = [judged(["Expected", "Where the input says so", "What Ontyvia proposed", "Its evidence", "What is wrong"],
                  expected, key)]
    if points:
        out += ["<h4>Conflicts and open points</h4>", judged(["What should be noticed", "What Ontyvia said"], points, key)]
    if extra:
        out += ["<h4>Proposed, but not expected</h4>", judged(["Proposed", "Its evidence", "Effect on the score"], extra, key)]
    return "".join(out)


# ---------------------------------------------------------------- the page

STYLE = """
:root{--bg:#fff;--fg:#1c2330;--soft:#5b6675;--line:#d9dee6;--panel:#f5f7fa;--accent:#1f5fbf;--ok:#0b6b3a;--okb:#e2f4e9;
--warn:#7a5200;--warnb:#fdf0d2;--bad:#a3261b;--badb:#fbe6e3;--mark:#fff0a8}
@media(prefers-color-scheme:dark){:root{--bg:#14181f;--fg:#e6eaf0;--soft:#9aa6b5;--line:#323a46;--panel:#1c222b;--accent:#8ab4f8;
--ok:#7fd6a2;--okb:#173524;--warn:#f0c674;--warnb:#3a2e12;--bad:#f5a097;--badb:#43201c;--mark:#5a4d10}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
header,main{max-width:1500px;margin:auto;padding:16px 24px}h1{font-size:24px;margin:8px 0}h2{font-size:20px;margin:32px 0 8px}
h3{font-size:17px;margin:28px 0 6px}h4{margin:18px 0 6px}small,.soft{color:var(--soft)}ul{margin:4px 0;padding-left:18px}
nav{position:sticky;top:0;z-index:2;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 24px;display:flex;
gap:8px;flex-wrap:wrap;align-items:center}
nav label{display:flex;gap:6px;align-items:center}button,select,input{font:inherit;color:inherit;background:var(--bg);
border:1px solid var(--line);border-radius:6px;padding:5px 9px}button{cursor:pointer}
button.main{background:var(--accent);color:var(--bg);border-color:var(--accent)}
:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
details{border:1px solid var(--line);border-radius:8px;margin:8px 0;background:var(--panel)}summary{padding:9px 12px;cursor:pointer;
font-weight:600}details>:not(summary){margin-left:12px;margin-right:12px}pre{white-space:pre-wrap;font:14px/1.55 system-ui,sans-serif}
.scroll{overflow-x:auto;margin:8px 0}table{border-collapse:collapse;background:var(--bg);width:100%}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}th{background:var(--panel);font-weight:600}
td table{font-size:13px}.result{min-width:1250px}.result td:nth-child(2){min-width:230px}code{font-size:13px;overflow-wrap:anywhere}
.tag{border-radius:5px;padding:2px 8px;font-weight:600;white-space:nowrap}.ok{color:var(--ok)}.warn{color:var(--warn)}
.bad{color:var(--bad)}.tag.ok{background:var(--okb)}.tag.warn{background:var(--warnb)}.tag.bad{background:var(--badb)}
mark{background:var(--mark);color:inherit}q{color:var(--soft)}.judge select,.judge input{display:block;width:190px;margin-bottom:6px}
[hidden]{display:none!important}
"""

SCRIPT = """
const $ = s => document.querySelector(s), all = s => [...document.querySelectorAll(s)];
let kept = {}; try { kept = JSON.parse(localStorage.getItem(STORE) || '{}'); } catch {}
const keep = () => { try { localStorage.setItem(STORE, JSON.stringify(kept)); } catch {} count(); };
const count = () => $('#count').textContent = Object.values(kept).filter(k => k.v || k.c).length + ' judged';
all('tr[data-id]').forEach(tr => { const id = tr.dataset.id, s = tr.querySelector('.judge select'), c = tr.querySelector('.judge input');
  if (kept[id]) { s.value = kept[id].v; c.value = kept[id].c; }
  const save = () => { kept[id] = {v: s.value, c: c.value}; keep(); }; s.onchange = save; c.oninput = save; });
const show = () => all('section[data-run]').forEach(x => x.hidden = x.dataset.run !== $('#case').value + '|' + $('#round').value);
$('#case').onchange = $('#round').onchange = () => { show(); scrollTo(0, 0); };
$('#copy').onclick = async () => {
  const text = 'My review of ' + STORE + '\\n' + (Object.entries(kept).filter(([, k]) => k.v || k.c)
    .map(([id, k]) => '- ' + id + ': ' + (k.v || 'comment') + (k.c ? '. ' + k.c : '')).join('\\n') || 'Nothing judged yet');
  $('#text').value = text; $('#out').hidden = false; $('#text').select();
  try { await navigator.clipboard.writeText(text); $('#copied').textContent = 'Copied.'; } catch { $('#copied').textContent = 'Copy the text below.'; } };
show(); count();
"""


def page(cases: list[Case], info: dict, predictions: dict[str, list[Prediction]], scores: dict[str, list[Score]]) -> str:
    rounds = max(len(r) for r in predictions.values())
    sections = []
    for c in cases:
        for i, (p, s) in enumerate(zip(predictions[c.name], scores[c.name]), 1):
            chips = table([a.capitalize() for a in AREAS], [[
                "–" if s.areas[a].f1 is None else f"<b>{100 * s.areas[a].f1:.0f}%</b><br><small>{len(s.areas[a].right)} right, "
                f"{len(s.areas[a].missed)} missed, {len(s.areas[a].invented)} invented</small>" for a in AREAS]])
            status = "" if p.status == "completed" else f"<p class=bad><b>The run did not finish: {E(p.status)}</b></p>"
            sections.append(
                f"<section data-run='{c.name}|{i}' hidden><h2>{E(c.name)}: {E(c.title)}</h2>{status}{chips}"
                "<h3>1. Input</h3><p class=soft>All that Ontyvia was given. Marked: passages the expected answer relies on.</p>"
                f"{input_section(c)}<h3>2. What was read from it</h3><p class=soft>Findings from each document and table, before "
                f"they were combined. Open a line to see them.</p>{reading_section(c, p)}<h3>3. What Ontyvia did with it</h3>"
                f"{steps_section(p)}<h3>4. Result and score</h3><p class=soft>Judge two things in each row: does the expected "
                "answer follow from the input, and is the verdict fair?</p>" + result_section(c, p, s, f"{c.name}, round {i}")
                + "</section>")
    options = "".join(f"<option value={c.name}>{E(c.name)}{' (held out)' if c.split == 'held-out' else ''}</option>" for c in cases)
    store = f"{info['model']} {info['at']}"
    return f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Benchmark review: {E(info['model'])}</title><style>{STYLE}</style></head><body>
<header><h1>Benchmark review: {E(info['model'])}</h1><p>Follow each case from top to bottom: input, what was read, what Ontyvia did,
result. All companies and numbers are invented, so only the text and tables shown here matter, not real business practice.
Your judgments are saved in this browser. When you are done, copy them and paste them into the chat.</p></header>
<nav><label>Case <select id=case>{options}</select></label><label>Round <select id=round>{''.join(
        f'<option>{i}</option>' for i in range(1, rounds + 1))}</select></label><span id=count class=soft></span>
<button id=copy class=main>Copy my review</button><span id=copied role=status></span></nav>
<main><div id=out hidden><textarea id=text rows=8 style="width:100%" aria-label="My review"></textarea></div>{''.join(sections)}</main>
<script>const STORE = {yaml.safe_dump(store, default_style='"', width=1000).strip()};{SCRIPT}</script></body></html>
"""


# ---------------------------------------------------------------- the file for an independent check

CHECK = """# Independent check of a benchmark

You are checking the answer key of a benchmark. A program reads the documents and tables below and proposes an ontology:
object types, relationships, rules and actions. Its proposal is compared with the expected answers below.

All companies and numbers are invented. **Judge only by the documents and tables in this file, not by real business practice.**

For every case, check each expected element:

1. Does it follow from the documents or the tables? Quote the sentence, or name the table and column.
2. Are the allowed values, the business key and the cardinalities right? `targetCardinality` says how many targets one source
   has, and `sourceCardinality` how many sources one target has.
3. Do the situations of each rule have the right expected result? `null` means that the value is not known. A rule must then
   give UNKNOWN, unless the known values already decide the result.
4. Is something clearly stated in the input but missing from the expected answers?
5. Would a careful reader reasonably reach a different answer? Then the key is too strict.

An alias is another accepted name. "Optional" elements are supported by the text but are not required.

Answer with one table per case: element | correct, wrong, too strict or missing | reason with a quote. List only elements that
are not correct, and state how many you checked. Do not suggest improvements to style or naming.
"""


def bundle(cases: list[Case]) -> str:
    """Everything that is needed to check the answer keys, in one Markdown file."""
    def block(title, text, language=""):
        return f"### {title}\n\n~~~{language}\n{text.strip()}\n~~~\n"

    out = [CHECK]
    for c in cases:
        out.append(f"## Case {c.name}: {c.title}\n")
        out += [block(f"Document {name}", text) for name, text in documents(c).items()]
        if (c.folder / "data.sql").exists():
            out.append(block("Tables", (c.folder / "data.sql").read_text(), "sql"))
        out += [block(f"Existing ontology {p.name}", p.read_text(), "yaml") for p in c.baseline_files]
        out += [block("Expected ontology", (c.folder / "expected.yaml").read_text(), "yaml"),
                block("Aliases, situations, conflicts, questions and evidence", (c.folder / "key.yaml").read_text(), "yaml")]
    return "\n".join(out)
