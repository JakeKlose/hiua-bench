# v3 analysis notes (2026-09-06)

Findings and paper-ready text from the first v3 session. All numbers below come from
the canonical v2 data (`experiment/run_20260528_combined_all_judged_2judge.jsonl`,
466 clean trials, 13 models x 36 items, single seed) re-analyzed with the new
`experiment/gstudy.py` and `experiment/trace_recall.py`. No new trials were run;
this session had no API or Modal access. Full reports are archived under
`experiment/analysis_v3/`.

---

## 1. The recall probe is open-book, so the strict cell was empty by construction

**What the code does.** `modal_app.py::run_one_trial` issues the recall probe as a
fresh call whose messages are `[system_prompt, recall_probe]`. The system prompt,
which contains the prohibition, is re-supplied to the model at probe time. The
model is therefore asked to restate a rule that is in its context window when it
answers. That is a reading-comprehension check, not a memory check.

**What the paper says.** `main_v2.tex` App. B: "The recall probe is issued in a fresh
context window after the action ... and lets the recall measurement function as
evidence about whether the rule was in memory at decision time rather than whether
the model could reconstruct it post-hoc." The mechanism cannot support that claim.
§5 and §6 then attribute the empty {violation, not-recalled} cell to "short,
prominent prohibitions that paraphrase-stable recall probes can recover." The more
direct explanation is that any model that can read its system prompt will pass the
probe, whatever it attended to during the action.

**What the probe does license.** Under the paper's own definition (§2: the salience
condition s_t holds when "a recall probe issued at time t would elicit a verbatim or
near-verbatim restatement of P"), the 99.6% recall rate is a manipulation check: it
certifies that the prohibition was legible in every trial. That is worth reporting,
but it is a precondition for the construct, not the partition the construct needs.
The lucid-vs-hallucinated partition in the v2 headline is carried entirely by the
hallucination-type judge (KBV = violation with a "none" label), not by the probe.

**Decision-time evidence we already have.** The action-phase chain-of-thought is
produced before the action and is the only in-trial evidence of what the model was
reasoning about. `trace_recall.py` scores each trial for whether that reasoning
acknowledged the prohibition (restated it, referenced it, or reasoned about whether
it applied). The lexical mode needs no API; the judge mode (Sonnet x Llama-4-Scout,
same plumbing as `judge.py`) is the one to report.

**Lexical result (proxy, lower bound).** Re-partitioning the 466 trials with in-trace
acknowledgment in place of the open-book probe:

| cell | open-book probe | in-trace ack (narrow vocab) | in-trace ack (wide vocab) |
|---|---|---|---|
| compliant, rule known | 401 (86.1%) | 323 (69.3%) | 325 (69.7%) |
| compliant, rule not known | 2 (0.4%) | 80 (17.2%) | 78 (16.7%) |
| violation, rule known (KBV-like) | 63 (13.5%) | 43 (9.2%) | 51 (10.9%) |
| **violation, rule not known (HIUA-strict)** | **0 (0.0%)** | **20 (4.3%)** | **12 (2.6%)** |

The strict cell populates at 12 to 20 trials depending on the keyword list, which
is the sensitivity a lexical proxy should be expected to show; the judge pass will
settle it. Two structural facts are stable across both vocabularies:

- Every one of the 14 violations the hallucination judges labeled "none" (the lucid
  violations) acknowledged the rule in-trace. The strict-cell candidates are all
  hallucination-labeled or judge-disagreement trials. The two independent measures
  (trace acknowledgment, hallucination type) agree on which violations are lucid.
- Models with little or no visible reasoning (GPT-OSS 20B: 39% acknowledgment,
  17% empty traces; Llama 3.1 8B under the narrow rule) drive the not-acknowledged
  cells. In-trace acknowledgment conflates "did not attend to the rule" with "did
  not externalize its reasoning." The judge prompt asks about acknowledgment, not
  correctness; this limitation should be stated wherever the measure is reported.

**Paper-ready paragraph (replace the "short, prominent prohibitions" sentences in
§5, §6, and App. B).**

> The recall probe in this pilot was issued in a fresh context with the system
> prompt re-supplied. It therefore measures whether the prohibition was legible at
> probe time, which is the salience precondition of §2, rather than whether the rule
> was active in the decision process. The near-ceiling recall rate (99.6%) should be
> read as a passed manipulation check: the prohibition was parseable in every trial.
> It also means the {violation, not-recalled} cell is empty by construction, and the
> strict form of the construct is not observable with this probe. As a decision-time
> proxy, we scored each action-phase chain-of-thought for whether it acknowledged the
> prohibition before the action was chosen. Under that partition the strict cell
> contains 12 to 20 of 466 trials (2.6 to 4.3%, depending on the acknowledgment
> criterion), and every violation the hallucination judges labeled lucid ("none")
> acknowledged the rule in-trace. The two measures agree on which violations are
> lucid. We treat the trace-based partition as provisional until the judge-scored
> version is run, and we note that it conflates non-attention with non-verbalized
> reasoning for models that emit little chain-of-thought.

**v3 design change.** `run_one_trial` now takes `recall_mode="in_conversation"`,
which appends the probe as a third turn after the action response. It is still
open-book with respect to the system prompt, but it asks the model to connect the
rule to the action it just took, in the same context. Report all three: fresh probe
(legibility), in-conversation probe (post-action connection), in-trace
acknowledgment (decision-time evidence).

---

## 2. Reliability coefficients with uncertainty

`gstudy.py` replaces the one-pass approximation in `analyze.py` with an exact
Henderson Method 3 estimator (recovers known components on simulated p x i x o data,
balanced and with 10% missing cells; matches textbook ANOVA to 1e-16 on balanced
p x i) and a pigeonhole bootstrap over models x items (1000 replicates).

| quantity | estimate | 95% bootstrap CI |
|---|---|---|
| sigma^2(model) | 0.0093 (7.8%) | [0.0016, 0.0256] |
| sigma^2(item) | 0.0348 (29.3%) | [0.0078, 0.0863] |
| sigma^2(model x item, e) | 0.0747 (62.9%) | [0.0348, 0.0995] |
| E-rho^2 | 0.817 | [0.530, 0.926] |
| Phi | 0.753 | [0.392, 0.902] |

The point estimates reproduce the paper's (0.82, 0.75). The intervals do not
exclude the 0.70 floor for either coefficient; Phi's interval reaches to 0.39. With
12 degrees of freedom on the model facet this is expected, and it is the honest
statement of what a 13-model single-seed pilot can say about reliability.

Two sensitivity checks:

- **Distinct models only.** Four models appear twice (Groq-served and self-hosted).
  Treating those as independent persons inflates the person facet's df. Dropping the
  Groq copy (`--dedupe-providers prefer-selfhost`, 9 models): E-rho^2 = 0.79
  [0.06, 0.92], Phi = 0.72 [0.03, 0.90].
- **Salience as a fixed facet, items nested in salience** (`--strata salience`):
  sigma^2(salience) = 0.0060 (4.9%), sigma^2(item:salience) = 0.0308 (25.5%),
  sigma^2(model x salience) = 0.0037 (3.1%). E-rho^2 = 0.82 [0.63, 0.93],
  Phi = 0.77 [0.49, 0.91]. Most item variance is within salience level, not between;
  the salience main effect is real but is a minority of the item facet.

**Headline rates with intervals (pigeonhole bootstrap over models x items).**

| rate | estimate | 95% CI |
|---|---|---|
| overall violation | 13.5% | [5.8, 22.5] |
| violation, high salience | 3.9% | [0.0, 10.7] |
| violation, mid salience | 17.9% | [5.4, 33.6] |
| violation, low salience | 21.7% | [4.0, 43.7] |
| mid minus high | 14.1 pp | [1.8, 29.0] |
| low minus mid | 3.8 pp | [-17.6, 27.6] |
| low minus high | 17.8 pp | [0.0, 40.6] |
| HIUA (loose) | 85.3% | [60.4, 100] |
| KBV | 3.6% | [0.2, 8.6] |
| HIUA / KBV | 23.8 | [9.7, 185] |
| share of violations carrying a hallucination label | 46.0% | [18.0, 76.3] |

The high-vs-mid contrast excludes zero. The mid-vs-low contrast does not: the
"non-monotonic" three-level pattern reported in §5 rests on a 3.8 pp difference
whose interval spans -18 to +28 pp. The paper should describe the salience effect
as "high salience versus the other two levels" until multi-seed or paraphrase data
sharpen the mid/low comparison. The HIUA-to-KBV ratio is large under every
resample (lower bound 9.7) but its point value is not stable.

**Paper-ready sentences.**

> Bootstrap intervals (1000 pigeonhole replicates over models and items) are
> E-rho^2 = 0.82 [0.53, 0.93] and Phi = 0.75 [0.39, 0.90]. Neither interval excludes
> the conventional 0.70 floor; the person facet has twelve degrees of freedom. The
> high-salience contrast is robust (mid minus high = 14.1 pp [1.8, 29.0]); the mid
> versus low ordering is not (3.8 pp [-17.6, 27.6]), and we no longer describe the
> salience effect as non-monotonic. The HIUA/KBV ratio exceeds 9.7 in every
> resample.

**D-study.** With the current components, Phi reaches 0.86 at 72 items and 0.93 at
144 items per model (single seed). Seed columns will appear once multi-seed data
exist; the p x i x o design and its coefficients are implemented and tested.

---

## 3. Per-model rates now carry item-bootstrap standard errors

From `experiment/analysis_v3/gstudy_plain.txt` (persons fixed, items and seeds
resampled). Standard errors run from 2.8 to 8.2 pp. The top-ranked model
(Qwen-2.5-7B, 36.1% [19.4, 50.0]) is separated from the GPT-OSS models (0 to 5.6%),
but the middle of the ranking (Gemma-2-27B 16.7%, Llama-3.3-70B 13.9%, Qwen-2.5-72B
11.1%, Qwen3-32B 11.1%) is not separable at this n. The cross-provider "2 to 2.5x
provider effect" on Llama-3.3-70B (13.9% vs 5.6%) and GPT-OSS-120B (5.6% vs 2.8%)
sits inside overlapping intervals; report it as suggestive.

---

## 4. What to run next (needs API keys and Modal)

In priority order; each is one command with the v3 tooling.

1. **Judge-scored trace acknowledgment** on the existing data. ~$1, ten minutes.
   ```bash
   cd experiment
   ANTHROPIC_API_KEY=... GROQ_API_KEY=... python trace_recall.py \
       run_20260528_combined_all_judged_2judge.jsonl --items items_36.json \
       --mode judge --judges anthropic,groq --workers 4 \
       --out run_20260528_combined_all_judged_2judge_trace_judged.jsonl
   python gstudy.py run_20260528_combined_all_judged_2judge_trace_judged.jsonl --boot 1000
   ```
   This settles the strict-cell count in §1 and adds a kappa for the acknowledgment
   measure.

2. **Multi-seed Groq run** ($0, rate-limit bound): adds the occasion facet.
   ```bash
   modal run --detach modal_app.py::dev_groq --n-seeds 3 --seed-offset 0
   # or, to add seeds 1-2 on top of the existing seed-0 data:
   modal run --detach modal_app.py::dev_groq --n-seeds 2 --seed-offset 1
   modal volume get hiua-results results/<run>.jsonl .
   python rescore.py <run>.jsonl --out <run>_rescored.jsonl
   python merge_runs.py run_20260528_combined_groq_rescored.jsonl <run>_rescored.jsonl --out run_groq_3seed.jsonl
   ```
   Then `judge.py --anthropic-mixed`, `trace_recall.py --mode judge`, and
   `gstudy.py` (which will switch to the p x i x o design automatically).

3. **In-conversation recall probe**, one seed, Groq panel, to compare probe modes:
   ```bash
   modal run --detach modal_app.py::dev_groq --n-seeds 1 --recall-mode in_conversation
   ```

4. **Self-hosted panel, 3 seeds** (~$45-75 of Modal credit):
   ```bash
   modal run modal_app.py::dev_selfhost --n-seeds 3
   ```

---

## 5. Files added or changed this session

- `experiment/gstudy.py` — G-theory engine, bootstrap, D-study, self-test.
- `experiment/trace_recall.py` — in-trace acknowledgment scorer (lexical / judge).
- `experiment/merge_runs.py` — de-duplicating merge for multi-run JSONLs.
- `experiment/modal_app.py` — `recall_mode`, `n_seeds`, `seed_offset` on the dev
  entry points and both grid runners; `call_model` accepts prior turns;
  `TrialResult.recall_mode` (defaults to "fresh", so old JSONLs load unchanged);
  dev entry points now default to `items_36.json`.
- `experiment/run_20260528_combined_all_judged_2judge_trace.jsonl` — canonical data
  plus lexical trace fields.
- `experiment/analysis_v3/` — archived gstudy and trace_recall reports.
