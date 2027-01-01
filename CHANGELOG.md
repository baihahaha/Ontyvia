# Release Notes

## v0.1.0 (2027-01-01)

**The first version of Ontyvia: a standalone prototype. It is not ready for production.** Use it to try the idea on one computer, with made-up or public data only.

Ontyvia describes what a company's business objects mean, which rules apply to them and what may be done with them, and connects those definitions to data. People, applications and AI agents then work with the same definitions.

### What works

| Area | What you can do |
|---|---|
| Ontology | Define objects, relationships, rules, functions, actions and permissions. Changes are checked, reviewed by a second person, versioned and can be rolled back. |
| Data | Read objects from SQLite and DuckDB, also when one object is spread over several sources. Every value shows where it comes from. |
| Rules | Check rules against the data. If something needed is missing, the answer is "unknown", never a guess. |
| Actions | Ontyvia checks permissions, rules and approval, and then passes the request on. The business system makes the change. |
| AI assistance (optional) | Propose an ontology from documents and tables, with the source of each proposal, contradictions and open questions. A person decides. |
| Ways to use it | Web page, HTTP API and command line, with two examples: banking and consumer services |

The core runs without AI and without any other product.

### What is missing for production

- **Login.** Users pick who they are from a list. The server therefore listens on this computer only.
- **Protection of real data.** Masking misses some personal data. Looking up an object can reveal the type of an object the user may not see (R5), and the steps of the AI agent have no classification check of their own (R6).
- **Connections.** Only local SQLite and DuckDB files can be read, and the business systems in the examples are simulated.
- **Operation.** A changed mapping needs a restart, and if the outcome of an action stays unknown, it must be settled outside Ontyvia. Large data volumes have not been tested.

### How well the AI proposals work

On six invented cases, Claude Haiku 5.5 scored between 96% and 100% in the five areas measured. **These numbers are provisional:** nobody independent has reviewed the expected answers, the latest changes to discovery have not been run with a real model, and Ontyvia has not been tried on a long, real document yet.

### Quality

439 automated tests pass. Five external reviews of the code led to many of the fixes. Details and known limits are in the [progress and test log](docs/progress-and-test-log.md).

### Fixed just before the release

- **Missing linked objects:** if a customer is linked to an account that does not exist, totals and counts are now "unknown". Before, the account was left out, and a limit could wrongly count as met.
- **Repeated requests:** if the outcome of an action is unknown, its rules are checked again before the request is sent again. Only rules that the business system guarantees itself are left to that system. If a rule no longer holds, nothing is sent, and a person has to check in the business system whether the first attempt worked.
- **Large ID numbers:** objects with 19-digit IDs can now be opened and followed, not only listed.
- **Invalid amounts:** infinity and "not a number" are now "unknown" in data and refused in requests. Before, they could meet a limit or cause an error.
- **Function results:** a result that is not a valid number, also as text, is now "unknown".
- **Example systems:** the payment system checks all amounts itself before a refund. The dispatch system remembers requests, so a late repeat cannot undo a newer driver change.
- **Order of pages and request keys:** pages have the same order on every source, and two actions with the same key are two requests.

**If you write your own execution adapter:** list in `guarantees` the rules that your system enforces itself, but only if it also never carries out the same request twice. Ontyvia cannot verify this. Without this, Ontyvia checks all rules again before it repeats a request.

### Compatibility

Formats, the API and stored data may change in any later version. Nothing is promised before v1.0.

### Next

- A trial with one real, public document.
- v0.2.0: reading data through Datyvia as an optional source, first for a company credit overview with made-up data.

### License

[Apache License 2.0](LICENSE)
