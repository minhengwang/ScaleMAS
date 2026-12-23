# ScaleMAS on ProgramBench: scores and trajectories

This directory holds 10 runs of ScaleMAS with 4 agents: one run per task on our 10-task ProgramBench set
([`tasks/eval10.txt`](../tasks/eval10.txt)), 6 hours of wall clock each. These are the ScaleMAS numbers we report.
For every run it contains:

- the official score;
- the team's submission and its per-test evaluation;
- the shared datastore;
- the prompt and the exact settings;
- the full trajectory of each of the 4 agents.

- [Scores](#scores)
- [Agent time: truncated responses and waiting](#agent-time-truncated-responses-and-waiting)
- [How these runs were configured](#how-these-runs-were-configured)
- [Code version](#code-version)
- [What is in each task directory](#what-is-in-each-task-directory)
- [Trajectories](#trajectories)
- [`results/usage/`](#resultsusage)

## Scores

**Score** is the share of the task's listed tests that pass when the official ProgramBench 1.2.5 evaluation runs on
the team's one submission (`n_resolved / n_tests`, computed by [`scalemas/pb_score.py`](../scalemas/pb_score.py) via
`score.py`). It is not best-of-4: the 4 agents share one `/work`, and that one repository is the submission.
**Cost** is the model's list price for the whole run (all 4 agents), as metered by our proxy. **Messages** counts the
`publish_message` calls that were accepted into the shared datastore. **Actions** counts tool calls, summed over the
4 agents.

| Task | Group | Score (%) | Tests passed | Cost | Messages | Actions | Run |
|---|---|---|---|---|---|---|---|
| `arq5x__bedtools2.dd57059` | dev | 74.8 | 788 / 1053 | $16.78 | 829 | 8541 | `sm6_bedtools2` |
| `gabotechs__dep-tree.60a95a2` | dev | 82.2 | 711 / 865 | $19.93 | 471 | 10331 | `sm5_deptree` |
| `go-critic__go-critic.9aea378` | dev | 76.9 | 379 / 493 | $21.21 | 1058 | 11603 | `sm4_gocritic` |
| `robertdavidgraham__masscan.b99d433` | dev | 68.6 | 1748 / 2549 | $14.95 | 707 | 7569 | `sm5_masscan` |
| `ivanceras__svgbob.6d00ad9` | random | 60.6 | 286 / 472 | $17.27 | 597 | 8754 | `sm6_svgbob` |
| `ammarabouzor__tui-journal.2b4540d` | random | 89.7 | 1258 / 1402 | $19.86 | 463 | 10780 | `sm6_tuijournal` |
| `oppiliappan__eva.41ae245` | random | 93.6 | 855 / 913 | $9.15 | 236 | 3126 | `sm5_eva` |
| `tstack__lnav.ee34494` | random | 33.6 | 332 / 989 | $18.45 | 873 | 8282 | `sm4_lnav` |
| `paradigmxyz__solar.5190d0e` | random2 | 58.0 | 1147 / 1978 | $18.14 | 433 | 7727 | `sm4_solar` |
| `wfxr__csview.8ac4de0` | random2 | 99.7 | 334 / 335 | $10.81 | 373 | 5391 | `sm5_csview` |
| **Mean, 4 dev tasks** | | **75.6** | | **$18.22** | | | |
| **Mean, all 10 tasks** | | **73.8** | | **$16.65** | | | |

Total model cost for the 10 runs: $166.55. One seed per task, so single-task differences of several points between
systems are within run-to-run noise.

Notes on individual runs:

- **eva.** About 40 minutes in, agent 0 stopped because the API rejected one of its requests as `invalid_prompt`
  (OpenAI's usage-policy filter); its `status` is `error`. The other 3 agents ran until the deadline, but agents 2
  and 3 spent 5.0 and 4.6 of their 6 hours waiting (see the next section). The lost agent and the waiting explain the
  low cost and action count.
- **csview.** In the official evaluation, test branch `efa8c407dbe3` holds only ignored tests and failed to report
  results (`results_read_failed`). The `score.json` files were written by the scoring code of the earlier code version
  (see [Code version](#code-version)). That code treated this branch error as an incomplete evaluation: for csview it
  left `"score": null` and `"complete": false`. The 99.7 in the table is `n_resolved / n_tests` = 334 / 335 from the
  same file, the same listed-tests score as for the other tasks. No listed test is affected by that branch.
- **`complete: false` in `result.json`.** This means the run's own bookkeeping was not clean. It does not affect the
  score.
  - **svgbob and tui-journal:** removing the containers at the end timed out, so their volumes were still in use
    (`cleanup_errors`; the empty `error` strings are timeouts).
  - **eva:** one agent ended with an error (above).

## Agent time: truncated responses and waiting

A large share of agent time in these runs went to waiting, not working. The cause is the interaction between the
model's truncated responses and `--nostop`:

1. Sometimes the model's reply came back truncated by the API (`status: "incomplete"`) before it contained any tool
   call. In **4,206** responses the model split its reasoning into about 100 small reasoning items of ~13 tokens each,
   and the API cut the reply off at its limit on output items (`incomplete_details.reason: "max_messages"`).
   - A normal reply has 1 reasoning item and 1 function call.
   - **93** more replies were cut off at `max_output_tokens`.
   - All 4,299 replies without a tool call were truncated ones. The agent never chose not to act: every step request
     requires a tool call (`tool_choice: "required"`).
2. Under `--nostop`, a reply without a tool call does not end the agent:
   - the harness drops the reply and sends the identical history again;
   - from the third such reply in a row, it first waits 30, 60, then 120 seconds;
   - the agent's context does not change, so it does not see the waiting.
3. With the same input, the retry is often truncated again. Half of the streaks ended within 3 tries, but some lasted
   up to 146 tries. In 33 cases an agent was still stuck when the run ended.

Per run (agent-hours = 4 agents × 6 h = 24 h per run):

| Task | Truncated replies (`max_messages`) | Waiting (agent-hours) | Share of agent time |
|---|---|---|---|
| bedtools2 | 409 | 10.6 | 44% |
| dep-tree | 438 | 10.6 | 44% |
| go-critic | 315 | 7.2 | 30% |
| masscan | 582 | 14.2 | 59% |
| svgbob | 303 | 8.2 | 34% |
| tui-journal | 325 | 7.4 | 31% |
| eva | 477 | 12.3 | 51% |
| lnav | 404 | 9.1 | 38% |
| solar | 393 | 11.2 | 47% |
| csview | 560 | 15.7 | 65% |
| **All 10 runs** | **4,206** | **106.4 of 240** | **44%** |

- **Per-agent numbers.** These are in each `result.json` (`nostop.nocall`, `nostop.backoff_s`).
- **Agents that waited most of the run.** 11 of the 40 agents waited more than 4 of their 6 hours. For example,
  bedtools agent 1 made only 200 actions; its siblings made 1,598 to 3,621.
- **Token cost.** The truncated replies also consumed output tokens: about 18% of all output tokens in the bedtools
  run, for example.
- **`hours_active` in `step_stats.json`** counts this waiting as active time.
- **Our reading.** The scores above were reached with that much of the team effectively idle, so they are likely a
  lower bound for this configuration. We report them as they are.
- **Fixing it.** It would mean handling truncated responses differently from idle replies in `scalemas/mini.py`; we
  have not rerun the 10 tasks with such a change.

## How these runs were configured

Each run used these settings (see `run.json` in each task directory):

- **Team:** 4 agents, model `gpt-6-luna`, reasoning effort `high`, seed 1.
- **Budget:** 6 h wall clock (`--wall 21600`); at most 16384 output tokens per call; a shared output-token budget of
  24M per run (never reached); at most 4 model calls in flight per run.
- **Compute:** 2.5 CPUs and 6 GB of memory per agent container; 10 CPUs for official scoring.
- **Flags:** `--paper-prompt --round-decay --nostop --shared-work --private-work --compact --compact-at 200000`.

What these flags do:

- `--paper-prompt`: the coordination text is the paper's Appendix C.4 datastore prompt, verbatim, followed by
  one line stating its limits.
- `--round-decay`: citation weights decay by 0.98^(1/4) per action, so 0.98 per round of 4 actions. The paper says
  weights decay by 0.98 "at every step of the group"; since its agents run asynchronously, reading a "step" as one
  action of each agent is our interpretation.
- `--shared-work`: the 4 agents work in one shared `/work`. At the end, the team submits that one repository.
  It is **not** best-of-4.
- `--private-work`: each agent also has a private `/mywork` that is never submitted. No agent wrote anything
  there.
- `--nostop`: no agent stops at a final answer; agents run until the deadline. Every step request sets
  `tool_choice: "required"`. A reply with no tool call (in these runs: a truncated reply) does not end the agent:
  the identical history is sent again, with waits of 30–120 s from the third such reply in a row (see the previous
  section). In the paper, agents stop at their final answer.
- `--compact --compact-at 200000`: once an agent's context reaches 200k tokens, the agent writes a summary of its
  work and continues from that summary.

`--shared-work`, `--private-work`, `--nostop` and `--compact` are not in the paper. They follow s3
([arXiv 2611.08615](https://arxiv.org/abs/2611.08615)), and the prompt sentences they add are s3's wording. We added
them so that ScaleMAS runs under the same conditions as the other multi-agent systems we compare against: one team
submission, running until the 6-hour deadline. The command that reproduces this configuration is in the
[README](../README.md#full-6-hour-run-the-configuration-of-these-results).

`run.json` also records machine-specific values of our runs (`out`, `base_url` pointing at our metering proxy,
`cpuset`) and two keys of the earlier code version that are no longer options (`backend: "docker"`, `scratch: null`).

## Code version

These runs used an earlier internal version of this code: the same method and settings, in a different file layout.
Each run's `fingerprint.json` lists that version's source files (with their old paths) and their sha256. They do not
match this repository's files byte for byte, because since the runs we have:

- moved the files into this layout;
- removed the launchers for our own cluster and cloud machines;
- removed an alternative container backend and an unused snapshot option;
- rewritten comments and documentation;
- made two small robustness fixes off the agent path: scoring now refuses a package whose export reported an error,
  and cleanup errors record the exception type.

The one change on the agent path: the per-run limit on model calls in flight is now a FIFO gate instead of a
semaphore. The limit is the same (4); with 4 agents and 4 permits, no request ever waits.

What the agents receive is unchanged. We verified it for all 10 runs:

- **Prompt.** Re-rendering the system prompt from each run's `run.json` with this repository reproduces `prompt.txt`
  byte for byte. `prompt.txt` is also the system message in every agent's mini-swe-agent trajectory.
- **First user message.** `Solve the ProgramBench task <task id> in /work.`, as in every trajectory.
- **Tools.** The tool definitions this repository sends (names, descriptions, `strict`, parameter schemas) equal the
  `tools` the API echoed back in all 86,776 logged model responses of all 40 agents (step and compaction-summary
  requests). The only extra field is `output_schema: null`, which the API adds to each tool.
- **Request parameters.** The parameters visible in those responses match what this repository sends:
  - sent: `model` `gpt-6-luna`, reasoning effort `high`, `max_output_tokens` 16384, `tool_choice` (`required` for
    steps, `none` for compaction summaries), `parallel_tool_calls` false, `store` false;
  - not sent, so the API defaults show: `truncation` `disabled`, no reasoning summary, no `instructions`, no
    `previous_response_id`.

[`tests/test_results.py`](../tests/test_results.py) re-checks the prompt and the first logged tool list of each
agent on every test run.

## What is in each task directory

`results/programbench/<task id>/`:

| File | Contents |
|---|---|
| `run.json` | Every `run.py` argument of the run |
| `prompt.txt` | The system prompt all 4 agents got. The first user message is `Solve the ProgramBench task <task id> in /work.` |
| `fingerprint.json` | sha256 of every source file the run used (see [Code version](#code-version)) |
| `score.json` | The official evaluation of the team's submission (`shared`: `score`, `n_resolved`, `n_tests`, per-branch errors), and, for reference only, of each agent's `/mywork` (`private_final`, not submitted) |
| `submission/` | The team's submission (`submission.tar.gz`: the shared `/work` at the deadline, packed as the files git would add), `pack.json`, and the official per-test evaluation output (`<task id>.eval.json`) |
| `result.json` | Per-agent outcome: `status` (`wall_or_signal` = ran until the deadline, `error` = stopped early, with the error text), `actions`, model `calls`, `nostop` (`nocall` = replies without a tool call, `backoffs`, `backoff_s` = seconds waited), `compaction`; plus `complete` and `cleanup_errors` for the run |
| `step_stats.json` | Per-agent steps, `hours_active` (includes waiting), input / cached / output tokens, context size per step. Derived from the trajectories by our batch tooling after the run, not written by `run.py` |
| `proxy_status.json` | The run's model cost at list price (`list_cost`, USD), from our metering proxy (not written by `run.py`) |
| `datastore.jsonl` | The shared ScaleMAS datastore, in order (see below) |
| `resources.jsonl` | Every file an agent exposed with `read_file`: its `File:<sha256>` address (citable in `refs`), its path and the content shown |
| `run.log` | The run's console log on the host |
| `trajectories/agent_<k>.jsonl.gz` | The full trajectory of agent k, k = 0–3 (see below) |
| `trajectories/agent_<k>.mini.json.gz` | mini-swe-agent's own trajectory file: the agent's context at the end of the run (after its last compaction), not the full history |
| `trajectories/encrypted_content_removed.json` | How many encrypted reasoning fields we blanked, and their total size |

## Trajectories

### What you can and cannot read

- **Readable:**
  - every model call, with its token usage;
  - every tool call with its arguments: the shell commands, files read, messages published, and searches;
  - every tool result: command output, datastore results, rejected publications with the reason;
  - every compaction summary the agent wrote;
  - the full shared datastore.
- **Not readable: the model's reasoning.** Reasoning items are present, but their `encrypted_content` is set to
  `null`, and their `summary` is empty.
  - `encrypted_content` is OpenAI's encrypted chain of thought. Only our API organization can decrypt it, and it made
    up about 93% of the raw logs (roughly 2.4 GB over the 10 runs).
  - The runs did not request reasoning summaries, so there was never any summary text.
- **Agent messages:** the model almost never wrote plain text. Under `--nostop` every step must be a tool call.

### `agent_<k>.jsonl.gz` format

The file is gzip, one JSON object per line, in order. `turn` is the agent's model-call index.

| Row | Meaning |
|---|---|
| `{"kind": "step", "turn", "t", "estimate_before", "response"}` | One model call. `t` is a Unix timestamp. `response` is the complete OpenAI Responses API object: `status` (`completed` or `incomplete`, with `incomplete_details`), `output` (the `reasoning` items and the `function_call` with `name` and JSON `arguments`), `usage` (input / cached / output / reasoning tokens). `estimate_before` is the harness's estimate of the context size in tokens before the call |
| `{"turn", "tool", "result"}` | The result of one tool call: `shell`, `read_file`, `publish_message`, `search_datastore` or `visit_messages`. A rejected call has `{"error": ...}` |
| `{"kind": "summary", "turn", "t", "estimate_before", "response"}` | The model call that wrote a compaction summary (`tool_choice: "none"`); the summary is the response's message text |
| `{"turn", "compaction": {"tokens_before", "tokens_after", "summary_chars"}}` | A compaction happened; the agent continues from the summary |
| `{"turn", "nostop_nocall", "wait_s", "response_status", "types", ...}` | A reply without a tool call (in these runs always truncated): `nostop_nocall` is the count in a row, `wait_s` the wait before the next try |

### `datastore.jsonl` format

One row per event, in order:

- `{"event": "step", "step": n}` marks the n-th agent action of the whole team. Each action advances the citation-weight
  decay.
- `{"event": "publish", "step": n, "message": {...}}` holds an accepted message:
  - `id`: `Message<i>`;
  - `sub_task`, `artifact`, `rationale`;
  - `refs`: the earlier messages or `File:<sha256>` resources it cites.

  Messages carry no author, as in the paper. To find who published a message, match its id with the
  `publish_message` results in the trajectories.

### Reading them

```python
import gzip, json

task = "results/programbench/gabotechs__dep-tree.60a95a2"

# What agent 0 did: each tool call and the start of its result.
with gzip.open(f"{task}/trajectories/agent_0.jsonl.gz", "rt") as f:
    for line in f:
        row = json.loads(line)
        if row.get("kind") == "step":
            for item in row["response"]["output"]:
                if item["type"] == "function_call":
                    print(row["turn"], item["name"], item["arguments"][:120])
        elif "tool" in row:
            print("   ->", str(row["result"])[:120])

# The messages the team published.
with open(f"{task}/datastore.jsonl") as f:
    for line in f:
        row = json.loads(line)
        if row["event"] == "publish":
            m = row["message"]
            print(m["id"], "|", m["sub_task"], "| refs:", m["refs"])
```

## `results/usage/`

`sm4.usage.jsonl.gz`, `sm5.usage.jsonl.gz` and `sm6.usage.jsonl.gz` are the metering proxy's logs for the three batches
the runs were made in, one machine per batch. Each file has one row per model call, with the run name, input / cached /
output / reasoning tokens and list cost.

- `sm4` ran lnav, solar and go-critic.
- `sm5` ran dep-tree, masscan, eva and csview.
- `sm6` ran bedtools, svgbob and tui-journal.
