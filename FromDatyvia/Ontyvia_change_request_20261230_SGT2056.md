# Change Request for Ontyvia: Read Data through Datyvia

**Date:** 2026-12-30 (SGT)
**Based on:** Ontyvia `d469a6b`, Datyvia `57eaf90`
**Status:** request. The Datyvia side is ready. All changes below are for the Ontyvia project to decide and make.

## 1. What is asked

**Please add Datyvia as an optional data source in Ontyvia, next to SQLite and DuckDB.**

| # | Change | Where |
|---|---|---|
| 1 | Let a source have settings other than a file path | `grounding/deployment.py` |
| 2 | Add a `datyvia` provider | `grounding/`, new file |
| 3 | Save and review references to tables | `cli.py`, project folder |
| 4 | Say why data could not be read | `errors.py`, new provider |
| 5 | Notice changed mappings and references without a restart | `workspace.py` |

The first use is a small **company credit overview** with made-up data (section 4).

Three things should stay as they are:

- **Ontyvia works without Datyvia.** Its local sources and their tests do not change.
- **Neither product imports the other's code.** They share only Datyvia's public HTTP interface.
- **Datyvia gets no Ontyvia-specific feature.** If something general is missing, please report it (section 6).

## 2. What Datyvia offers

The [consumer guide](../docs/consumer-guide.md) describes the interface. [ontology_provider.py](../examples/ontology_provider.py) is a working example of the methods Ontyvia calls: `assets`, `asset`, `refresh`, `profile` and `fetch`. It is a starting point to adapt, not a finished part.

| Need | Request |
|---|---|
| Find a table | `POST /v1/resolve` |
| Fields and keys | `GET /v1/assets/{id}` |
| What the table supports | `GET /v1/assets/{id}/capabilities` |
| Rows | `POST /v1/assets/{id}/read` |
| Earlier versions of the fields | `GET /v1/assets/{id}/history` |
| Row, distinct and empty counts | `POST /v1/assets/{id}/profile` |

## 3. The changes

### Change 1: Source settings

`Environment.load` creates every provider from `data_dir / s["path"]`, so only files work. Each provider should receive its own settings instead. For example:

```yaml
sources:
  crm: { provider: sqlite, path: crm.db }          # as today
  credit:
    provider: datyvia
    url: http://127.0.0.1:8080
    token: env:DATYVIA_TOKEN                       # a reference, never the token itself
    source: company-data                           # the name of the source in Datyvia
    references: references.yaml
```

- Refuse a token written directly in the file, without repeating it in the error message.
- Allow plain `http` only for this computer. Otherwise require `https`.
- Do not contact Datyvia while loading. Ontyvia should start even if Datyvia is off, as it does today with an unavailable source.

### Change 2: The provider

It implements `MetadataProvider` and `DataAccessProvider`. Ontyvia already includes `httpx`, so no new dependency is needed. These points are easy to miss:

| Point | Why |
|---|---|
| Leave `exact_text = False` | Datyvia sorts text the way the source does. Ontyvia then compares and orders text itself |
| Accept up to 500 keys in a sorted or limited `fetch` | `ReadSession.scan` relies on it. The example stops at 100 and must be changed. Datyvia has no limit of its own for Postgres |
| Follow `next_cursor` to the end, and fail if `truncated` is true | A shortened list of loans would give a wrong total |
| Turn `int64` and `decimal` values from text into `int` and `Decimal` | Datyvia sends them as text to keep every digit |
| Send `expected_generation` and `expected_schema_version` with every data request | Datyvia then refuses to read a table that has changed since it was mapped |
| Raise `InvalidRequest` for an unknown table or column | The example raises a plain `KeyError` |
| Treat an answer that is not valid JSON as unavailable | A proxy in between may send an error page |

### Change 3: References

A reference names the exact table version a mapping was made for. It contains no secrets.

```yaml
sales.customer: { asset_id: ast_7f3k9, generation: 1, schema_version: 4 }
```

Two commands would be enough. The names are only suggestions:

- **`ontyvia references add <source> <table>`** looks up the table and saves its reference.
- **`ontyvia references review`** compares each saved reference with the table as it is now, and lists what changed in the fields, keys and links the mapping uses.

The example's `review` function already makes this comparison. **A person should confirm before a reference is updated**, even if the result is `compatible`. A changed primary key always needs a closer look, because the same object could then appear twice.

### Change 4: Reasons for missing data

Today every failure would appear as "source unavailable". These cases need different actions:

| Datyvia answers | What the user should learn |
|---|---|
| `STALE_METADATA`, reason `version_changed` | The table changed. Review the mapping |
| `STALE_METADATA`, reason `source_changed` | Datyvia must scan the source again |
| `STALE_METADATA`, reason `missing` | The last scan did not find the table |
| `PERMISSION_DENIED`, `NOT_FOUND` or `UNAUTHENTICATED` | Ontyvia's access to the table is missing or was removed |
| `SOURCE_DENIED` | Datyvia's own account may not read the table |
| `SOURCE_UNAVAILABLE`, `TIMEOUT` or no connection | Try again later |
| `LIMIT_EXCEEDED`, or an incomplete result | Too much data, or too many requests |
| Any other error | The request failed. Show the code |

**Make the new error classes subclasses of `SourceUnavailable`.** The runtime already turns that error into "unknown" in rules and into a warning on objects. A new, unrelated error class would bypass this protection.

Do not show whether a hidden table exists. Datyvia deliberately answers `NOT_FOUND` in both cases.

### Change 5: Reloading

`Workspace.engine` is rebuilt only when a new ontology version is published, so a corrected mapping or reference has no effect until a restart.

Please also rebuild it when `deployment.yaml`, `sources.yaml` or the references file changes. As today, the last valid setup should stay in use if the new one is invalid. All files should be switched together, never a new mapping with old references.

## 4. First use: company credit overview

It only reads data, and its ontology is written by hand. The point is to test the connection, not the AI features. **Use made-up data only.** Real data needs the owner's separate approval.

| Element | Content |
|---|---|
| Company | Identifier, name, credit limit, currency of the limit, end date of the limit |
| Loan | Identifier, type, amount, currency, start date, due date |
| Link | A company has loans |
| Question | Do the loans stay within the limit? |

The answer must be **yes**, **no** or **unknown**. It is unknown when:

- any loan, or the result as a whole, could not be read completely,
- the limit is missing, or there is more than one,
- an amount or currency is missing, or the currencies differ,
- a loan is past its due date, or the limit is past its end date.

The last point is a safe default until someone who knows the business decides. An overdue loan may still be owed, so leaving it out could wrongly give "yes". Whether an amount is the original sum or what is still owed is also undecided.

A company that truly has no loans is within its limit. "No loans" and "loans could not be read" must never look the same.

## 5. How to check it

| Check | Expected |
|---|---|
| Existing Ontyvia tests | All pass, without Datyvia installed |
| Totals below, equal to and above the limit | Yes, yes, no |
| Each reason for "unknown" in section 4 | Unknown, with the reason |
| More than 1,000 loans for one company | Complete total |
| 101 to 500 keys in a sorted or limited request | Correct rows |
| Datyvia stopped, or its token removed | A clear reason, never an empty list |
| Permission removed while Ontyvia runs | Refused on the next request |
| A mapped field renamed, then Datyvia scans | Refused until the reference is reviewed |
| Reference updated while Ontyvia runs | Used without a restart |
| A table the service has no access to | Refused |

Most of these can use simulated Datyvia answers. At least one test should run both products as separate programs, with a throwaway database.

To prepare Datyvia for that test, add the database as a source, then create a service with `READ` on the needed tables only. The [README](../README.md) shows the commands. Do not give Ontyvia an administrator token or the `NATIVE_QUERY` permission.

## 6. What to know, and what to send back

- **Datyvia sees one caller: Ontyvia.** It cannot tell which person is asking. Until both products have real sign-in, anyone who can open Ontyvia can see whatever its service may read. This is acceptable for one person on one computer, not for a team.
- **A company and its loans are read in separate requests.** Data could change in between. Please show when the data was read, and do not present the answer as an official credit decision.

**Please report back:**

1. anything missing or awkward in Datyvia's interface,
2. anything in the consumer guide that was wrong or unclear,
3. how long it takes to open one company, and how many requests that needs.

## 7. Suggested order

1. Changes 1, 2 and 4, tested with simulated answers.
2. Changes 3 and 5.
3. The credit overview with made-up data, with both programs running.

Not needed now: MCP, writing data, reading documents through Datyvia, and queries across sources.
