# Extraction benchmark

Measures how good the ontology is that Ontyvia proposes from documents and databases, so that a change to a prompt, a model or the code can be judged by numbers.

```bash
uv run python -m benchmarks list                 # the cases and the state of their answer keys
uv run python -m benchmarks run                  # offline, free, development cases
uv run python -m benchmarks run --split all      # with the held-out cases
uv run --all-extras --env-file .env python -m benchmarks run --split all --repeat 3 --model claude-haiku-5-5 --budget 0.25
```

Only `--model` costs money. It needs `--budget`. Before each call the highest possible cost is set aside, assuming one token per byte, and no call is made that could go over the limit. The prices are written in the code, so for a hard guarantee also set a limit in the provider's account.

Every run saves four files in `var/benchmarks`, which Git ignores:

| File | Use |
|---|---|
| `…-review.html` | For people. Traces each result from the input to the score. |
| `…-report.md`, `…-report.json` | Scores and mistakes |
| `…-answers.json` | Everything the run produced. After an answer key is corrected, `python -m benchmarks score FILE` scores it again without calling the model. |

**No answer key has been reviewed yet.** Until then, every report says so and no result counts as a baseline.

## Cases

All companies, people and numbers are invented.

| Case | Use | Input | What it tests |
|---|---|---|---|
| `disputes` | development | 2 documents, 4 tables | Documents and data that disagree; reuse of an existing concept; irrelevant text |
| `loans` | development | 2 documents | No data at all; two documents that contradict each other |
| `cards` | development | 6 tables | No documents, abbreviated names, a link that is not declared, a two-part key |
| `membership` | development | 1 document, 3 tables | Changing an ontology that already exists |
| `complaints` | held out | 2 documents, 3 tables | Other words for shared concepts; a voucher is not a refund; a chat export |
| `transfers` | held out | 2 documents, 3 tables | A rule with an exception; a circular that overrides the policy |

Held-out cases show whether an improvement also works on material it was not made for. Reports give their scores but not their mistakes, unless `--reveal` is used. Do not tune prompts to them.

## Scores

An answer is split into small claims, such as "a Dispute has a status" or "that status is an enumeration". Each is right, missed or invented. F1 combines the three; 100% means nothing missed and nothing invented.

| Area | What counts |
|---|---|
| Concepts | Objects, business keys, properties, types and lists of allowed values. Defining an existing concept again counts as invented. |
| Relationships | Both ends and both cardinalities. It does not matter from which side a relationship is declared. |
| Rules and actions | Rules are run on prepared situations and must give the right result in all of them, including "unknown". Their wording does not matter. Actions need the right objects, effects and preconditions. A clearly stated rule must be found (D33). If the text says that only one role may do something, a Policy must say so. An action or policy that cannot work earns nothing. |
| Conflicts and questions | Contradictions flagged on the right element, and open points raised as questions |
| Evidence | Whether the quoted passage or table really supports the definition. Each quote that no document contains is a mistake. |

There is no overall score: a good value in one area must not hide a bad one in another.

Not scored: descriptions, required flags, data classification, outputs and other parameters of actions, mappings to tables, and whole actions carried out with different roles and approvals. A high score therefore does not mean that an ontology is ready for use. Names must match the key or one of its accepted alternatives, so a sensible name that nobody thought of counts as wrong. Read the list of mistakes before trusting a number. Whether a question was raised is recognized by keywords, which is approximate.

## Reviewing a result

Open `…-review.html` in a browser and choose a case. The page follows one run from top to bottom:

1. **Input:** the documents and tables. Passages that the expected answer relies on are marked.
2. **What was read from it:** what the model returned for each document, whether its quotes are really in the document, and what Ontyvia derived from the tables without the model.
3. **What Ontyvia did with it:** every step, what was reused or left out and why, assumptions and open questions.
4. **Result and score:** for each expected element, where the input says so, what was proposed, its evidence and the verdict. For rules, also the result in every prepared situation.

Choose a judgment in each row. **Copy my review** collects them as text. The page also shows the mistakes of held-out cases, so do not use those to improve prompts.

## Reviewing the answer keys

No knowledge of the industry is needed. The invented documents and tables are the only authority: an expected answer is right if it follows from them.

Each case folder contains `documents/` and `data.sql` (the input), `expected.yaml` (the expected ontology) and `key.yaml`:

| Part of `key.yaml` | Meaning |
|---|---|
| `aliases`, `either` | Other names, types and cardinalities that are accepted |
| `optional`, `optionalScenarios` | What the text also supports. Proposing it is neither rewarded nor punished. |
| `scenarios` | The situations in which rules are run |
| `conflicts`, `questions` | What should be flagged or asked |
| `evidence` | The passages or tables that support each element |

`python -m benchmarks bundle FILE` writes all inputs and expected answers as one file, with instructions, for someone else or another AI to check.

After a review, add the case to `reviews.yaml` with the fingerprint that `list` prints. Any later change to the case ends the review.
