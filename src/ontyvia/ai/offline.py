"""A provider with no model behind it, so the whole pipeline runs and can be tested offline.

It recognizes a few plain sentence patterns ("A dispute is ...", "Each dispute
concerns exactly one transaction."). It is a stand-in for development, not a
substitute for a real model.
"""

from __future__ import annotations

import re

from ontyvia.ai.llm import Capabilities, LLMProvider, Result, Step, ToolCall
from ontyvia.ai.vectors import singular

NOUN = r"[a-z][a-z-]*(?: [a-z][a-z-]*){0,2}"
QUANTITY = {"exactly one": "1..1", "at most one": "0..1", "one or more": "1..n", "any number of": "0..n",
            "zero or more": "0..n", "many": "0..n"}


def _pascal(text):
    parts = re.findall(r"[a-z0-9]+", text.lower())
    if parts:
        parts[-1] = singular(parts[-1])
    return "".join(p.capitalize() for p in parts)


def _camel(text):
    p = "".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", text))
    return p[:1].lower() + p[1:]


class OfflineProvider(LLMProvider):
    model = "offline-patterns"
    capabilities = Capabilities(context_tokens=1_000_000, local=True)

    def structured(self, task, instructions, content, schema):
        if task != "extract-ontology":
            return Result({}, self.model)
        text = " ".join(re.sub(r"^#.*$", "", c.text, flags=re.M) for c in content)
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", re.sub(r"\s+", " ", text).strip())
        out = {"objects": {}, "relationships": [], "rules": [], "actions": [], "openQuestions": []}

        def obj(name):
            return out["objects"].setdefault(name, {
                "name": name, "kind": "entity", "description": "", "synonyms": [], "identity": [], "occurredAt": "",
                "properties": [], "quote": ""})

        for s in sentences:
            if m := re.match(rf"^(?:An?|The) ({NOUN}?)(?: \(also called ([^)]+)\))? is (an event|an?|the) (.+)$", s):
                o = obj(_pascal(m.group(1)))
                o |= {"description": s, "quote": s, "kind": "event" if m.group(3) == "an event" else "entity",
                      "synonyms": re.split(r",\s*| or ", re.sub(r"\ban? ", "", m.group(2))) if m.group(2) else []}
            elif m := re.match(rf"^Each ({NOUN}) is identified by (?:its|an?) ({NOUN})\.$", s):
                o, key = obj(_pascal(m.group(1))), _camel(m.group(2))
                o["identity"] = [key]
                self._property(o, key, s)
            elif m := re.match(rf"^Each ({NOUN}?) has (an? .+)\.$", s):
                o = obj(_pascal(m.group(1)))
                for part in re.split(r",\s*(?:and )?|\s+and\s+", m.group(2)):
                    if part := re.sub(r"^(?:an?|the)\s+", "", part.strip()):
                        self._property(o, _camel(part), s)
            elif m := re.match(rf"^Each ([a-z]+(?: [a-z]+)?) ([a-z]+(?: (?:by|to|for|from|against|about))?) "
                               rf"({'|'.join(QUANTITY)}) ({NOUN})\.$", s):
                source, verb, quantity, target = m.groups()
                name = _camel(verb)
                out["relationships"].append({
                    "name": name, "inverseName": _camel(f"{source} {verb} of"), "source": _pascal(source),
                    "target": _pascal(target), "sourcesForOneTarget": "0..n",
                    "targetsForOneSource": QUANTITY[quantity],
                    "description": s, "quote": s})
            elif m := re.match(rf"^(?:{NOUN}|[A-Z][a-z -]+?) (?:can|may) ([a-z]+) an? ({NOUN})\.$", s):
                verb, target = m.group(1), _pascal(m.group(2))
                creates = verb in ("open", "create", "file", "raise", "register")
                out["actions"].append({
                    "name": verb.capitalize() + target, "description": s, "quote": s, "preconditions": [],
                    "parameters": [] if creates else [{"name": _camel(m.group(2)), "type": f"object-ref<{target}>"}],
                    "effects": [{"change": "creates" if creates else "updates", "target": target}]})
                if who := re.match(rf"^Only an? ({NOUN}?) (?:can|may) ", s):
                    out["actions"][-1] |= {"performedBy": [who.group(1)], "nobodyElse": True, "performerQuote": s}
            elif re.search(r"\b(must|may not|cannot|only|within)\b", s):
                out["rules"].append({"name": "", "description": s, "parameters": [], "condition": "", "message": s,
                                     "quote": s})
        for r in out["rules"]:
            r["name"] = _pascal(" ".join(r["description"].split()[:6]))
        out["objects"] = list(out["objects"].values())
        return Result(out, self.model)

    @staticmethod
    def _property(o, name, sentence):
        kind = ("decimal" if re.search(r"amount|price|total", name, re.I)
                else "date" if re.search(r"date|deadline", name, re.I) else "string")
        if all(p["name"] != name for p in o["properties"]):
            o["properties"].append({"name": name, "type": kind, "required": False, "values": [], "description": ""})

    def step(self, instructions, transcript, tools):
        """Follows the obvious plan: read everything requested, converge, propose."""
        goal = transcript[0].context
        done = [(c.name, c.input) for t in transcript if t.step for c in t.step.calls]
        plan = [("search_ontology", {"query": goal["description"]})]
        plan += [("extract_from_document", {"document": d}) for d in goal["documents"]]
        plan += [("analyze_assets", {"source": s, "assets": a}) for s, a in goal["assets"].items()]
        plan += [("converge", {}), ("create_proposal", {"title": f"Discovered: {goal['description']}"})]
        for i, (name, data) in enumerate(plan):
            if (name, data) not in done:
                return Step("", [ToolCall(f"call-{i}", name, data)], self.model)
        return Step("The proposal is ready for review.", [], self.model)
