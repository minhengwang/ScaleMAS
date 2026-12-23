# ScaleMAS on ProgramBench: scores and trajectories

These are 10 runs of ScaleMAS with 4 agents, one run per task, on our 10-task ProgramBench set
([`tasks/eval10.txt`](../tasks/eval10.txt)). Each run gets 6 hours of wall clock. They are the ScaleMAS numbers we
report.

## Scores

**Score** is the share of the task's listed tests that pass when the official ProgramBench 1.2.5 evaluation runs on the team's one
submission. It is computed as `n_resolved / n_tests` by [`scalemas/pb_score.py`](../scalemas/pb_score.py) (`score.py`). **Cost** is the model's list
price for the whole run (all 4 agents), as metered by our proxy. **Messages** counts the `publish_message`
calls that landed in the shared datastore. **Actions** counts tool calls, summed over the 4 agents.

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

Total model cost for the 10 runs: $166.55.

Notes on two runs:

- **eva.** About 1 hour in, agent 0 stopped because the API rejected one of its requests as `invalid_prompt`
  (OpenAI's usage-policy filter). The other 3 agents ran the full 6 hours. This explains its lower cost and
  action count.
- **csview.** In the official evaluation, test branch `efa8c407dbe3` holds only ignored tests and failed to report
  results (`results_read_failed`). So `score.json` has `"score": null`, and the 99.7 in the table is
  `n_resolved / n_tests` = 334 / 335 (`package_score`). That is the same listed-tests score as for the other tasks.

## How these runs were configured

Each run used these settings (see `run.json` in each task directory):

- **Team:** 4 agents, model `gpt-6-luna`, reasoning effort `high`, seed 1.
- **Budget:** 6 h wall clock (`--wall 21600`); at most 16384 output tokens per call; a shared output-token budget of
  24M per run (never reached); at most 4 model calls in flight per run.
- **Compute:** 2.5 CPUs and 6 GB of memory per agent container; 10 CPUs for official scoring.
- **Flags:** `--paper-prompt --round-decay --nostop --shared-work --private-work --compact --compact-at 200000`.

What these flags do:

- `--paper-prompt`: the coordination text is the paper's Appendix C.4 datastore prompt, verbatim, followed by
  its limits.
- `--round-decay`: the paper's citation-weight decay of 0.98 per round of all agents, applied per action as
  0.98^(1/4).
- `--shared-work`: the 4 agents work in one shared `/work`. At the end, the team submits that one repository.
  It is **not** best-of-4.
- `--private-work`: each agent also has a private `/mywork` that is never submitted. No agent wrote anything
  there.
- `--nostop`: agents keep working until the deadline. Every step request sets `tool_choice: "required"`. A reply with
  no tool call does not end the agent: the next request goes on the same history, after a backoff from the
  third such reply in a row. In the paper, agents stop at their final answer.
- `--compact --compact-at 200000`: once an agent's context reaches 200k tokens, it is summarized and the agent
  continues from the summary.

`--shared-work` and `--nostop` are not in the paper. We added them so that ScaleMAS runs under the same
conditions as the other multi-agent systems we compare against: one team submission, using the full 6 hours. The
command that reproduces this configuration is in the [README](../README.md#full-6-hour-run-the-configuration-of-these-results).

`run.json` also records machine-specific values of our runs (`out`, `base_url` pointing at our metering proxy,
`cpuset`) and two keys of the earlier code version that are no longer options (`backend: "docker"`, `scratch: null`).

**Code version.** These runs used an earlier internal version of this code: the same method and settings, in a
different file layout. Each run's `fingerprint.json` lists that version's source files (with their old paths) and
their sha256. They do not match this repository's files byte for byte: since the runs we moved files into this
layout, removed launchers for our own cluster and cloud machines, an alternative container backend and an unused
snapshot option, and rewrote comments and documentation. The one code change on the run path: the per-run limit on
model calls in flight is now a FIFO gate instead of a semaphore (the same limit, 4; with 4 agents and 4 permits no
request ever waits).

What the agents receive is unchanged. We verified it for all 10 runs:

- **Prompt.** Re-rendering the system prompt from each run's `run.json` with this repository reproduces `prompt.txt`
  byte for byte. `prompt.txt` is also the system message in every agent's mini-swe-agent trajectory.
- **First user message.** `Solve the ProgramBench task <task id> in /work.`, as in every trajectory.
- **Tools.** The tool definitions this repository sends (names, descriptions, `strict`, parameter schemas) equal the
  `tools` the API echoed back in every one of the 86,776 logged model responses (step and compaction-summary
  requests) of all 40 agents, apart from the `output_schema: null` field the API adds to each tool.
- **Request parameters.** The parameters visible in those responses match what this repository sends: `model`
  `gpt-6-luna`, reasoning effort `high`, `max_output_tokens` 16384, `tool_choice` `required` for steps and `none` for
  compaction summaries, `parallel_tool_calls` false, `store` false; parameters it does not send show the API
  defaults (`truncation` `disabled`, no `instructions`, no `previous_response_id`).

[`tests/test_results.py`](../tests/test_results.py) re-checks the prompt and the first logged tool list of each
agent on every test run.

## What is in each task directory

`results/programbench/<task id>/`:

| File | Contents |
|---|---|
| `run.json` | Every `run.py` argument of the run |
| `prompt.txt` | The system prompt all 4 agents got. The first user message is `Solve the ProgramBench task <task id> in /work.` |
| `fingerprint.json` | sha256 of every source file the run used (see "Code version" above) |
| `result.json` | Per-agent outcome: `status` (`wall_or_signal` = ran until the deadline, `error` = stopped early, with the error text), action and model-call counts, NOSTOP no-call replies and backoffs, compactions |
| `step_stats.json` | Per-agent steps, active hours, input / cached / output tokens, context size per step (derived from the trajectories by our batch tooling after the run; not written by `run.py`) |
| `score.json` | The official evaluation of the team's submission (`shared`), and for reference only, of each agent's `/mywork` (`private_final`, not submitted) |
| `proxy_status.json` | The run's model cost at list price (`list_cost`, USD), from our metering proxy (not written by `run.py`) |
| `datastore.jsonl` | The shared ScaleMAS datastore, in order. A `{"event": "step"}` row marks each agent action, which advances the citation-weight decay. A `{"event": "publish"}` row holds the published message: `id` (`Message<i>`), `sub_task`, `artifact`, `rationale` and `refs`. |
| `resources.jsonl` | Every file an agent exposed with `read_file`: its `File:<sha256>` address (citable in `refs`), its path and the content shown |
| `submission/` | The team's submission (`submission.tar.gz`, the shared `/work` packed with git at the deadline), `pack.json`, and the official per-test evaluation output (`<task id>.eval.json`) |
| `run.log` | The run's console log on the host |
| `trajectories/agent_<k>.jsonl.gz` | The full trajectory of agent k (gzip, one JSON object per line), described below |
| `trajectories/agent_<k>.mini.json.gz` | mini-SWE-agent's own trajectory file: the agent's context at the end of the run (after the last compaction), not the full history |
| `trajectories/encrypted_content_removed.json` | How many encrypted reasoning fields we blanked, and their total size |

### Trajectory format (`agent_<k>.jsonl.gz`)

There is one row per event, in order. `turn` is the agent's model-call index.

| Row | Meaning |
|---|---|
| `{"kind": "step", "turn", "t", "estimate_before", "response"}` | One model call. `response` is the complete OpenAI Responses API object: `output` holds the `reasoning` items (with their readable summaries) and the `function_call` items; `usage` holds token counts. `estimate_before` is the context size (in tokens) before the call. |
| `{"turn", "tool", "result"}` | The result of one tool call: `shell`, `read_file`, `publish_message`, `search_datastore` or `visit_messages` |
| `{"kind": "summary", ...}` | The model call that wrote a compaction summary |
| `{"turn", "compaction": {"tokens_before", "tokens_after", "summary_chars"}}` | A compaction happened |
| `{"turn", "nostop_nocall", "wait_s", "response_status", "types", ...}` | A reply with no tool call. NOSTOP requests again on the same history after `wait_s` seconds. |

**Removed:** `encrypted_content` in every reasoning item is set to `null`. It is OpenAI's encrypted chain of
thought. Only our API organization can decrypt it, and it made up about 93% of the raw logs, roughly 2.4 GB
over the 10 runs. The reasoning summaries and everything else are unchanged.

## `results/usage/`

`sm4/5/6.usage.jsonl.gz` is the metering proxy's log for the three batches the runs were made in (one machine
each): one row per model call, with the run name, input / cached / output / reasoning tokens and list cost. Batch `sm4` ran lnav, solar and
go-critic. `sm5` ran dep-tree, masscan, eva and csview. `sm6` ran bedtools, svgbob and tui-journal.
