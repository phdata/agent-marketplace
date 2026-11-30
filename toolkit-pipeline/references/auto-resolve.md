# Auto-resolve: agents pre-answering the review queue

The review queue is the expensive part of a conversion. A wave of forty contracts collapses to
a handful of distinct questions, but somebody still has to answer each one, and most of those
answers are already written down — in the Informatica mapping, the procedure body, or the
Alteryx workflow the spec was extracted from. Discovery doesn't read that source; it reads the
spec and the warehouse. So it asks about a `TO_DATE` format that the original expression states
plainly two directories away.

Auto-resolve closes that gap: one agent per contract reads the original ETL source and proposes
an answer to each of that contract's open items. The person then reviews proposals instead of
composing answers from scratch.

**It does not remove the human from the loop.** It changes the question from *what should this
be?* to *is this right?* — and `accept` is where a person still says yes. Nothing an agent
writes reaches a contract until then.

## When to offer it

Offer it when all three hold:

- **There is input code to read.** A conversion plugin has it by construction. A plain
  `/toolkit-pipeline:discover` run on a hand-authored dataspec usually does not — there the
  agents would have only the spec the questions already came from, which answers nothing. Skip
  the offer then, or ask whether source exists somewhere.
- **The queue is big enough to be worth it.** Under about five distinct questions, asking the
  user directly is faster than briefing agents and reviewing their output.
- **The items are about the source, not about intent.** `[LOW CONFIDENCE]`,
  `[MULTIPLE CANDIDATES]`, `[COMPLEX TRANSFORM]`, `[UNMAPPED]` and `[PROCEDURAL LOOP]` are
  largely answerable from the source. `[SPEC AMBIGUITY]` and `[LOAD STRATEGY]` often are not —
  they ask what the business wants, and the source shows only what it currently does.

Put the choice plainly and let the user pick:

> 38 review items across 9 distinct questions. I can work through them with you one at a time,
> or start one agent per contract to read the original workflow each spec came from and propose
> an answer for every open item — you'd review the proposals before any of them is applied.
> Which do you want?

Never start the agents without being asked to. It spends tokens per contract, and a user who
knows the estate may have faster answers than any amount of reading.

## How to run it

### 1. Find the work

```bash
python3 <plugin>/scripts/review_queue.py items --json --dir <discovery-out>
```

Each row carries its contract, item number, tag and description. Group the rows by contract:
one agent per contract **that has open items**, and none for the rest. Cap it at roughly six
agents in flight; a hundred contracts is a queue of batches, not a hundred agents at once.

### 2. Brief each agent

The brief is the only context an agent gets, so it must name files, not describe them. Include:

- the contract name and the `--dir` to pass back
- its open items **verbatim** — number, tag, full description
- the absolute path of the spec the contract came from
- the absolute path of the **original source** for that pipeline, and what it is
- the hard rules below, in full

What counts as the original source, per plugin:

| Plugin | The input code an agent reads |
|---|---|
| `alteryx-etl-conversion` | the `.yxmd`/`.yxwz` the spec's workflow came from, plus any `.yxmc` macros it calls |
| `informatica-etl-conversion` | the staged mapping XML under `waves/<id>/xml/`, found by content with `infa_corpus.py find <mapping>` |
| `procedure-etl-conversion` | the `.sql` procedure script named by the spec's `<schema>.<procedure>` stem |
| `toolkit-pipeline` | usually nothing — see *When to offer it* |

The spec filename gives the pipeline away: specs are `<mapping-or-workflow-or-procedure>__<target>.discovery.yaml`,
and the contract directory is named after the spec.

### 3. The hard rules every agent gets

Put these in the brief as rules, not suggestions:

- **Write only proposals**, with
  `review_queue.py draft --contract <name> --item <n> "<answer>" --source "<where it came from>" --dir <dir>`.
- **Never edit `data-contract.json`**, the spec, or any workflow, mapping or procedure file.
- **Never run `toolkit`.** Not discovery, not `--resolve`, not pipeline-build. Extraction and
  resolution are the operator's to run, and a resolve sweep mid-triage would apply half a queue.
- **Never set `approvedByHuman`.**
- **Cite the source in `--source`** — the tool, port, statement or line the answer came from. A
  proposal citing nothing is the hardest kind to review, and the script says so.
- **Leave an item alone when the source does not answer it.** An uncommented item is a correct
  outcome, and much better than a plausible guess. Say which ones were left and why.
- **Answer about the source, not the warehouse.** An agent cannot see the target tables, row
  counts or match rates; a `[JOIN FAILED]` match rate is evidence from discovery, and what the
  source can add is whether that join is the one the original ETL made.

Ask each agent to report back: how many items it answered, how many it left, and the ones it
was least sure of.

### 4. Review before promoting

```bash
python3 <plugin>/scripts/review_queue.py drafts --dir <discovery-out>
```

This is the step that makes the whole thing safe, so don't skim it. Read:

- **every proposal with no `from:` line** — nothing was cited, so nothing supports it
- **the repeated question** — the same idiom answered twelve times is where one wrong reading
  does the most damage, and where a user's single correction fixes all twelve
- **anything tagged `STALE`** — the item's description changed underneath the proposal, which
  means discovery re-ran. Stale proposals are never promoted; re-run those or answer by hand.

Show the user the proposals, grouped the way the queue groups them, and get a decision. Then:

```bash
python3 <plugin>/scripts/review_queue.py accept --dir <discovery-out>
```

`accept` writes each proposal into its item's `comment` field — which is what `--resolve`
reads — re-checking each item's description first, and drops the promoted proposals from the
sidecar. `--contract <name>` promotes one contract at a time, which is the right pace when the
first review turned up problems. `--dry-run` shows what would land.

A batch that reads badly is thrown away whole, leaving every contract exactly as it was:

```bash
python3 <plugin>/scripts/review_queue.py discard --dir <discovery-out>
```

Then carry on into the `--resolve` sweep as usual. Everything downstream is unchanged: the
resolver still applies comments item by item, still refuses what contradicts an earlier change,
and still sets `approvedByHuman` only when nothing is left open.

## Two things that will bite

**Don't broadcast a group decision while agents are running.** `review_queue.py comment <group>`
writes across every contract in a group, including ones an agent is drafting against. Let the
batch finish, promote or discard, and then use group comments for what the agents left.

**Proposals live beside the contract**, in `<contract-dir>/review-drafts.json`. They are not
toolkit artifacts: `--resolve` never reads them, `pipeline-build` never sees them, and deleting
them loses nothing but the proposals. They are also the audit trail of what was proposed versus
what a person accepted, so keep them until the wave is built if that matters to you.
