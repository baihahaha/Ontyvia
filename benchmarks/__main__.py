"""uv run python -m benchmarks run           scores the offline extractor on the development cases, at no cost
uv run python -m benchmarks score FILE    scores saved answers again, for example after an answer key was corrected
uv run python -m benchmarks list          shows the cases and whether their answer keys are reviewed
uv run python -m benchmarks bundle FILE   writes the inputs and expected answers as one file for an independent check"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from benchmarks.cases import ROOT, Case, Prediction, load
from benchmarks.review import bundle, describe, page
from benchmarks.score import AREAS, Area, Score, score
from ontyvia.ai import agent, discovery
from ontyvia.ai.llm import AnthropicProvider, LLMError, LLMProvider
from ontyvia.ai.offline import OfflineProvider
from ontyvia.core.catalog import Catalog
from ontyvia.core.metamodel import Namespace

# USD per million tokens (input, output), checked on 2026-12-29. Haiku costs five times as much above 100,000 tokens.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-6": (2.00, 10.00), "claude-opus-5-6": (4.00, 20.00)}
MAX_OUTPUT = 16_000  # what the adapter allows per call
OVERHEAD = 5_000  # tokens that a provider may add to a call by itself, for example for tools and answer formats


class Budget:
    """Shared by all cases of a run. Money for a call is set aside before the call is made."""

    def __init__(self, limit: float | None = None):
        if limit is not None and not (math.isfinite(limit) and limit > 0):
            raise ValueError("A budget is a positive amount")
        self.limit, self.spent, self.reserved, self.stopped = limit, 0.0, 0.0, False
        self.lock = threading.Lock()

    def reserve(self, usd: float):
        with self.lock:
            if self.limit is not None and self.spent + self.reserved + usd > self.limit:
                self.stopped = True
                raise LLMError("The budget of this benchmark run is used up")
            self.reserved += usd

    def settle(self, reserved: float, usd: float):
        with self.lock:
            self.reserved -= reserved
            self.spent += usd
            if self.limit is not None and self.spent > self.limit:  # the provider counted more than was possible
                self.stopped = True


class Meter(LLMProvider):
    """Counts what a provider costs, refuses a call that could go over the budget, and keeps the extractions."""

    def __init__(self, provider: LLMProvider, budget: Budget):
        self.provider, self.model, self.capabilities, self.budget = provider, provider.model, provider.capabilities, budget
        if budget.limit is not None and provider.model not in PRICES:
            raise ValueError(f"The price of {provider.model} is not known, so its cost cannot be limited")
        self.price = PRICES.get(provider.model, (0, 0))
        self.spent, self.calls, self.input, self.output = 0.0, 0, 0, 0
        self.extractions: list[dict] = []

    def _cost(self, tokens_in, tokens_out):
        factor = 5 if "haiku" in self.model and tokens_in > 100_000 else 1
        return factor * (tokens_in * self.price[0] + tokens_out * self.price[1]) / 1e6

    def _call(self, method, *args):
        # A token is at least one byte, so this is more than the input can be.
        size = len(json.dumps([str(a) if not isinstance(a, str) else a for a in args])) + OVERHEAD
        reserved = self._cost(size, MAX_OUTPUT)
        self.budget.reserve(reserved)
        cost = reserved  # a call that failed may have been charged
        try:
            self.calls += 1
            answer = method(*args)
            tokens = answer.usage.get("inputTokens") or 0, answer.usage.get("outputTokens") or 0
            self.input, self.output = self.input + tokens[0], self.output + tokens[1]
            cost = self._cost(*tokens)
            return answer
        finally:
            self.spent += cost
            self.budget.settle(reserved, cost)

    def structured(self, task, instructions, content, schema):
        answer = self._call(self.provider.structured, task, instructions, content, schema)
        self.extractions.append({"document": ", ".join(c.source for c in content), "data": answer.data})
        return answer

    def step(self, *args):
        return self._call(self.provider.step, *args)


# ---------------------------------------------------------------- answers: run once, score as often as needed

def answer(case: Case, provider: LLMProvider, budget: Budget) -> dict:
    meter, started = Meter(provider, budget), time.monotonic()
    with tempfile.TemporaryDirectory() as folder:
        p = case.run(meter, Path(folder))
    own = p.catalog.namespaces.get(case.namespace)
    return {"input": case.input_fingerprint, "base": case.base_fingerprint, "status": p.status,
            "namespace": own.dump() if own else None,
            "evidence": p.evidence, "remarks": p.remarks, "trace": p.trace | {"extractions": meter.extractions},
            "calls": meter.calls, "inputTokens": meter.input, "outputTokens": meter.output, "usd": round(meter.spent, 6),
            "seconds": round(time.monotonic() - started, 1)}


def prediction(case: Case, saved: dict) -> Prediction:
    # Answers from before 2026-12-30 do not say which base they were given for.
    if saved["input"] != case.input_fingerprint or saved.get("base", case.base_fingerprint) != case.base_fingerprint:
        raise SystemExit(f"The input of {case.name} has changed since these answers were given. Run the case again.")
    spaces = [n for n in case.baseline if n.namespace != case.namespace]
    if saved["namespace"]:
        spaces.append(Namespace.model_validate(saved["namespace"]))
    return Prediction(Catalog(spaces), saved["evidence"], saved["remarks"], saved["status"], saved["trace"])


def collect(cases: list[Case], repeat: int, provider: LLMProvider, budget: Budget) -> dict:
    """Cases run side by side. A round ends before the next begins, so an exhausted budget hits all cases alike."""
    out = {c.name: [] for c in cases}
    for i in range(repeat):
        with ThreadPoolExecutor(len(cases)) as pool:
            for c, saved in zip(cases, pool.map(lambda c: answer(c, provider, budget), cases)):
                out[c.name].append(saved)
        print(f"Round {i + 1} of {repeat} is done, {budget.spent:.4f} USD so far", file=sys.stderr)
    return out


# ---------------------------------------------------------------- report

def percent(value: float | None) -> str:
    return "–" if value is None else f"{100 * value:.0f}%"


def total(areas: list[Area]) -> Area:
    return Area(*(sum((getattr(a, part) for a in areas), []) for part in ("right", "missed", "invented")))


def report(cases: list[Case], info: dict, scores: dict[str, list[Score]], reveal: bool) -> tuple[str, dict]:
    runs = info["answers"]
    drafts = [c.name for c in cases if c.review != "reviewed"]
    everything = [r for rs in runs.values() for r in rs]
    summary = {k: v for k, v in info.items() if k != "answers"} | {"cases": {}} | {
        k: round(sum(r[k] for r in everything), 5) for k in ("calls", "inputTokens", "outputTokens", "usd")}
    tokens = summary["inputTokens"] + summary["outputTokens"]
    lines = [f"# Extraction benchmark: {info['model']}", "",
             f"{info['at']}, commit {info['commit']}, prompts {' and '.join(info['prompts'])}. {summary['calls']} calls, "
             f"{tokens:,} tokens, {summary['usd']:.4f} USD.", ""]
    if drafts:
        lines += [f"**DRAFT: not a baseline.** Nobody has reviewed these answer keys yet: {', '.join(drafts)}.", ""]
    if info["stoppedByBudget"]:
        lines += ["**Incomplete:** the budget was used up. Cases that could not finish count as missed.", ""]
    lines += ["Each score is F1, the balance between what was found and what was invented. With several runs, the lowest "
              "and highest are shown.", "",
              f"| Case | {' | '.join(a.capitalize() for a in AREAS)} |", f"|---|{'---|' * len(AREAS)}"]
    for c in cases:
        cells = []
        for a in AREAS:
            values = [s.areas[a].f1 for s in scores[c.name] if s.areas[a].f1 is not None]
            low, high = (min(values), max(values)) if values else (None, None)
            cells.append(percent(low) if percent(low) == percent(high) else f"{percent(low)} to {percent(high)}")
        lines.append(f"| {c.name}{' (held out)' if c.split == 'held-out' else ''} | {' | '.join(cells)} |")
    overall = {a: total([s.areas[a] for ss in scores.values() for s in ss]) for a in AREAS}
    lines.append(f"| **All** | {' | '.join(f'**{percent(overall[a].f1)}**' for a in AREAS)} |")
    lines += ["", "| All cases | Right | Missed | Invented | Precision | Recall |", "|---|---|---|---|---|---|"]
    for a, x in overall.items():
        lines.append(f"| {a.capitalize()} | {len(x.right)} | {len(x.missed)} | {len(x.invented)} | {percent(x.precision)} "
                     f"| {percent(x.recall)} |")
    for c in cases:
        hidden = c.split == "held-out" and not reveal
        summary["cases"][c.name] = {"review": c.review, "fingerprint": c.fingerprint, "runs": [{
            **{k: r[k] for k in ("status", "calls", "seconds", "usd")},
            "scores": {a: {"f1": x.f1, "right": len(x.right), "missed": len(x.missed), "invented": len(x.invented)} | (
                {} if hidden else {"details": {k: [describe(i) for i in getattr(x, k)] for k in ("missed", "invented")}})
                for a, x in s.areas.items()}} for r, s in zip(runs[c.name], scores[c.name])]}
        lines += ["", f"## {c.name}: {c.title}", ""]
        if hidden:
            lines.append("Held out: mistakes are not listed, so that nobody tunes a prompt to them.")
            continue
        for i, (r, s) in enumerate(zip(runs[c.name], scores[c.name]), 1):
            if len(runs[c.name]) > 1:
                lines += [f"### Run {i}", ""]
            if r["status"] != "completed":
                lines += [f"**{r['status']}**", ""]
            for a, x in s.areas.items():
                for word in ("missed", "invented"):
                    if items := getattr(x, word):
                        lines.append(f"- {a.capitalize()}, {word}: {'; '.join(map(describe, items))}")
            lines += [f"- Nearly right: {name}. {candidate} is right in {passed} of {of} situations."
                      for name, (candidate, passed, of) in s.near.items()]
            lines += [f"- {q}" for q in r["trace"].get("questions", []) if "was left out because" in q]
            lines.append("")
    return "\n".join(lines) + "\n", summary


def render(info: dict, stem: Path, reveal: bool):
    cases = [c for c in load() if c.name in info["answers"]]
    predictions = {c.name: [prediction(c, r) for r in info["answers"][c.name]] for c in cases}
    scores = {c.name: [score(c, p) for p in predictions[c.name]] for c in cases}
    text, summary = report(cases, info, scores, reveal)
    stem.with_name(stem.name + "-report.md").write_text(text)
    stem.with_name(stem.name + "-report.json").write_text(json.dumps(summary, indent=2, default=str))
    stem.with_name(stem.name + "-review.html").write_text(page(cases, info, predictions, scores))
    print(text)
    print(f"Saved as {stem}-report.md and -report.json. For people: {stem}-review.html", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m benchmarks", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    r = commands.add_parser("run")
    r.add_argument("--split", choices=["development", "held-out", "all"], default="development")
    r.add_argument("--case", help="only this case")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--model", help=f"a real model, which costs money: {', '.join(PRICES)}")
    r.add_argument("--budget", type=float, help="the most this run may cost, in USD; required with --model")
    r.add_argument("--out", type=Path, default=ROOT / "var" / "benchmarks")
    s = commands.add_parser("score")
    s.add_argument("file", type=Path, help="the -answers.json of an earlier run")
    b = commands.add_parser("bundle")
    b.add_argument("file", type=Path)
    for p in (r, s):
        p.add_argument("--reveal", action="store_true", help="list the mistakes of held-out cases in the report too")
    args = parser.parse_args(argv)
    if args.command == "list":
        for c in load():
            print(f"{c.name:12} {c.split:12} {c.review:9} {c.fingerprint}  {c.title}")
        return
    if args.command == "bundle":
        args.file.parent.mkdir(parents=True, exist_ok=True)
        args.file.write_text(bundle(load()))
        return
    if args.command == "score":
        render(json.loads(args.file.read_text()), args.file.with_name(args.file.name.removesuffix("-answers.json")),
               args.reveal)
        return
    if args.model and (args.model not in PRICES or args.budget is None):
        parser.error(f"--model needs --budget, and one of: {', '.join(PRICES)}")
    if args.budget is not None and not (math.isfinite(args.budget) and args.budget > 0):
        parser.error("--budget must be a positive amount")
    cases = load(args.split, args.case)
    if not cases or args.repeat < 1:
        parser.error("There is nothing to run")
    provider = AnthropicProvider(args.model) if args.model else OfflineProvider()
    budget = Budget(args.budget)
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    info = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "model": provider.model, "commit": commit,
            "prompts": [discovery.PROMPT_VERSION, agent.PROMPT_VERSION],
            "answers": collect(cases, args.repeat, provider, budget), "stoppedByBudget": budget.stopped}
    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.out / f"{datetime.now():%Y%m%d-%H%M%S}-{provider.model}"
    stem.with_name(stem.name + "-answers.json").write_text(json.dumps(info, indent=1, default=str))
    render(info, stem, args.reveal)


if __name__ == "__main__":
    main()
