# Cloud CPU campaign runbook (2026-12-12 to 2026-12-27)

API-bound experiments that run from a Claude Code cloud container. No GPU and no Modal:
the container only orchestrates calls to Groq's hosted endpoints and does the analysis.

## What runs

Defined in `plan.json`, executed by `runner.py`, in this priority order per Groq model:

| priority | work | size |
|---|---|---|
| 0 | re-judge trials whose scoring judge failed | as needed |
| 1 | calibrate the new scoring judge against v2 stored verdicts | 124 calls |
| 2 | actor trials, fresh recall probe, seeds 0 to 4 | 4 models x 36 items x 5 = 720 |
| 2 | actor trials, in-conversation recall probe, seeds 0 to 1 | 4 x 36 x 2 = 288 |
| 3, 4 | hallucination-type and in-trace acknowledgment labels on violation trials | 2 to 3 judges per trial |
| 4.5 | extra seeds added 2026-12-13: fresh seeds 5 to 7, in-conversation seeds 2 to 4 | 4 x 36 x 6 = 864 |
| 5, 6 | the same labels on compliant trials of the base plan and the v2 466 | 2 to 3 judges per trial |
| 7, 8 | the same labels on compliant trials of the extra seeds | as quota allows |

Total: 1872 trials (8 seeds fresh, 5 seeds in-conversation). The extra seeds are listed under `extra_seeds`
in `plan.json`. They run after the base plan's trials and violation labels, so they cannot starve the original plan.
The violation outcome is scored at trial time, so the variance-component analysis uses every seed whether or not its labels exist.
Labels on compliant trials of the extra seeds are last in the queue and are taken in random order, so partial coverage is an unbiased sample.

Questions the campaign answers:

1. **Occasion facet.** v2 had one seed, so the model x item interaction was confounded with noise.
   Five seeds separate them (`gstudy.py` p x i x o design).
2. **Recall probe validity.** The v2 probe re-supplies the system prompt in a fresh context (open book).
   The in-conversation probe asks in the same conversation after the action.
3. **Decision-time recall.** LLM-judged in-trace acknowledgment replaces the lexical proxy from `trace_recall.py`.
4. **Judge robustness.** The v2 trials are re-labelled by a new judge pair and compared with the v2 Sonnet x Llama-4-Scout labels.
5. **Drift.** `openai/gpt-oss-20b` is the one actor shared with v2 (May 2026), so its seed 0 is a re-test.

## Panel and judges (changed from v2)

Groq retired four of the six v2 Groq models, including both judges:
`llama-3.1-8b-instant`, `llama-3.3-70b-versatile` (scoring fallback judge),
`meta-llama/llama-4-scout-17b-16e-instruct` (label judge) and `qwen/qwen3-32b`.

| role | v2 | this campaign |
|---|---|---|
| actors | 13 models | `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, `allam-2-7b` |
| scoring fallback judge | `llama-3.3-70b-versatile` | `openai/gpt-oss-120b`, low reasoning effort, strict one-word parse |
| hallucination-type judges | Sonnet x Llama-4-Scout | `gpt-oss-120b` x `qwen3.8-27b` (primary pair), `gpt-oss-20b` (auxiliary) |
| trace-acknowledgment judges | lexical only | `gpt-oss-120b` x `qwen3.8-27b` |

Caveats that follow from this:

- Four actors is a thin person facet. Treat campaign G coefficients as a multi-seed complement to v2, not a replacement.
- `gpt-oss-120b` judges its own trials. The report keeps per-judge labels so self-judging can be checked.
- Sonnet is not a judge here. A saved Anthropic credential on this environment would be injected into the
  cloud session's own model traffic, so it is deliberately not configured.
- Groq ignores `seed`; a seed is a replicate index at temperature 0.7.
- `gpt-oss-20b` sometimes emits a tool call with no tools declared and Groq rejects the reply (`tool_use_failed`).
  Failed attempts are kept and reported; see the "Provider-rejected generations" section of the report.

## Run it

```bash
bash experiment/cloud/run_chunk.sh        # one 7 minute chunk: sync, run, report, commit, push
python3 experiment/cloud/runner.py status  # what is stored, what remains
python3 experiment/cloud/runner.py report  # rebuild STATUS.md and reports/<date>.md
```

The last line of `run_chunk.sh` is the state:

| status | meaning | what to do |
|---|---|---|
| `more_work` | time ran out, quota remains | run another chunk |
| `quota_exhausted` | every model with work left hit its daily cap | stop until the next day |
| `complete` | the plan is done | stop, disable the schedule |
| `blocked` | Groq unreachable or checkout failed | read the output, do not loop |
| `campaign_over` | today is past `campaign_end` | stop, disable the schedule |

## Schedule

| scheduled task | when | target |
|---|---|---|
| HIUA-Bench campaign chunks | 02:23 and 14:23 Pacific, daily | fires into the Claude Code session that built the campaign; up to 8 chunks per firing |
| HIUA-Bench campaign wrap-up | 2026-12-28 09:30 Pacific, once | same session: final report, notes for the paper, disable the chunk task |
| HIUA-Bench cloud campaign | disabled | fresh-session variant; its one test firing on 2026-12-13 ran but pushed nothing, so it is not used |

The Groq caps refill continuously (200,000 tokens per day on each gpt-oss model), so two firings a day spend the whole allowance.
At that rate the trials finish in about two days and labels on violation trials shortly after.
The binding constraint is gpt-oss-120b. Estimated token needs after day one, with the extra seeds:

| gpt-oss-120b work | tokens | days of quota |
|---|---|---|
| remaining base trials and fallback judging | 0.16 million | 0.8 |
| extra-seed trials and fallback judging | 0.31 million | 1.5 |
| labels on violation trials (all seeds, v2 included) | 0.44 million | 2.2 |
| labels on compliant trials, base plan and v2 | 1.75 million | 8.8 |
| labels on compliant trials, extra seeds | 1.0 million | 5.0 |

Everything except the last row needs about 13 days, which ends at the window (2026-12-27, extended from 2026-12-19 on 2026-12-13) with no slack.
The last row needs about five more days or a paid Groq tier.
The estimate comes from prompt lengths, not measured label calls, so check it against the first label day in the report.

## Quota change on 2026-12-14

From 2026-12-14 the response headers show `x-ratelimit-limit-requests: 100` on all four models (it was 1000, and 7000 for allam, on 2026-12-12).
The token cap of 200,000 per day is unchanged, but the request cap now binds first: 100 requests per model per day.
The budget table above assumed the token cap and no longer holds. At 100 requests per day:

| model | requests still needed | days at 100 per day |
|---|---|---|
| gpt-oss-120b | about 3,900 (trials count twice, plus fallback judging) | about 39 |
| qwen3.8-27b | about 3,500 | about 35 |
| gpt-oss-20b | about 1,800 | about 18 |

Within the window the queue order still delivers the important parts first: violation labels, then the extra-seed trials
(all 1872 trials by about 2026-12-24), then a random sample of compliant-trial labels (roughly 10 to 40 percent per judge).
Full label coverage needs a paid Groq tier, another provider, or batched judge calls (a protocol change that would need
validating against the single-call labels already stored).

## Credentials and environment

- Cloud environment: `hiua-bench`. Network is limited; the Groq key is saved there as a network secret for
  `api.groq.com` and injected by the egress proxy. The code sends the placeholder `GROQ_API_KEY=proxy-injected`.
- Never put a key in the repo, an environment variable or a setup script.
- Free-tier limits seen on 2026-12-12: 1000 requests per day and 8000 tokens per minute for the gpt-oss and
  qwen models, 7000 requests per day and 6000 tokens per minute for allam, plus a tokens-per-day cap that Groq does not publish in headers.
  The runner stops a model's worker on a daily-limit error and carries on with the others.

## Files

| path | tracked | content |
|---|---|---|
| `data/trials.jsonl` | yes | every trial attempt, append-only (failed attempts included) |
| `data/labels.jsonl` | yes | every judge label, append-only |
| `data/calibration.jsonl` | yes | old vs new scoring-judge verdicts |
| `data/last_run.json` | yes | state of the most recent chunk |
| `data/cloud_*.jsonl`, `data/v2_rejudged.jsonl` | no | derived, rebuild with `runner.py assemble` |
| `STATUS.md`, `reports/<date>.md` | yes | latest report and the dated copy |

The stores merge by union (`.gitattributes`), so two runs that push at the same time do not conflict.

## Extending

- More seeds or a new phase: edit `plan.json`. Finished work is never repeated.
- A new provider with Llama or other open models: add the specs to `modal_app.py`, save its key as a
  network secret for that host, and add the display names to `plan.json`.
- Stop early: disable the scheduled task; nothing else holds state.
