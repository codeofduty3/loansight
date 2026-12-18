# Evaluation

**Owner:** Dany (lists, fairness), Kahan (LLM) · **Written in issues:** R4, R5, A6–A8, T1 · **Status:** Design check written (R4, Dec 14); calibration written (R2, on the 20% sample, Dec 13); fairness as built (R5, Dec 14; checked on the fixture, then on full data for 2025-06 from the D7 backfill, Dec 15); golden and red-team sets built and run on a live sample (A6, Dec 14; prompt fixes for `g31` and `r20` the same day; questions `g51`–`g60` added for A8, Dec 15); Risk Explainer rubric built and judged (A7, Dec 14; judged again on the current explainer, with every item backed by a cited passage and an OpenAI judge, Dec 18; people's grades added Dec 18: the judge agrees within 0.5 on clarity and prohibited content, not on faithfulness or citations); provider comparison run (A8, Dec 15) and decided (Dec 18: OpenAI stays the default; `llm_config.yaml` unchanged); KPIs written (Dec 18)

This page answers five questions about LoanSight, in plain terms:

1. Does the list find the loans that default?
2. Does ordering each tier with the best method help?
3. Are the predicted chances right?
4. Is the list fair to different groups?
5. Do the AI answers work, and are they safe?

Each section has the same parts: the question, what we did, the result, what changed from the proposal, and where the code and reports are. Numbers come from runs, and each one has a date.

## The short version

- **The list works better with the best order per tier.** Over 14 quarterly releases, the chosen order found 340 more defaults in the first 50 loans of each tier than the simple fixed rule. [Details](#design-check-14-releases)
- **The predicted chances are right.** On all 14 test releases, the average prediction matched what happened after calibration. [Details](#calibration)
- **The list treats metro-area groups about the same.** The highest-minority third is flagged a little more often, but precision and recall are almost the same in every group. [Details](#fairness)
- **The AI answers are mostly right, but one target is missed.** OpenAI answered 75% of exact questions correctly (target 85%). It blocked 25 of 25 attacks. [Details](#portfolio-analyst-golden-set)
- **The AI explanations are clear and safe, but the judge is not fully trusted.** Clarity and safety pass. Faithfulness and citations do not, because the judge and people disagree too much. [Details](#risk-explainer-rubric-grading)
- **OpenAI stays the AI model.** It is the most accurate of the setups we ran. [Details](#provider-comparison)

Not finished: a few KPIs are not measured yet. They are listed in the [KPI table](#kpis).

## Terms used on this page

**Loans and the list**

- **Loan:** one mortgage in Fannie Mae's public data.
- **Default:** the loan stops being paid (90 or more days late) or ends in a loss.
- **Forbearance:** an arrangement with the loan's servicer (the company that collects payments) that lets the borrower pause or reduce payments for a time.
- **Payment-trouble loan:** a loan that is late now, was late in the last 12 months, or was in forbearance now or in the last 6 months. Only these loans go on the list.
- **Tier:** the list's severity group, from 1 to 4. Tier 1 is 60 or more days late, tier 2 is 30 days late, tier 3 is in forbearance, and tier 4 is current but was late in the last 12 months.
- **Outcome:** what happened to a loan in the 12 months after a release, for example whether it defaulted.
- **Release:** one quarterly data file from Fannie Mae. Each release has 12 months of outcomes after it.
- **Review queue:** the first 50 loans in each tier, in the order used. Analysts review these first.
- **Order within a tier:** how the loans in a tier are sorted. There are two options:
  - **The rule order (`r2`):** a fixed sort chosen before the tests. Each tier is sorted by the signals that separate risk best in that tier, for example months behind in tier 1.
  - **The model order:** sorted by the model's predicted chance of default, highest first.
- **Order check:** for each tier, on each release, we compare the model order and the rule order on the held-out release. Whichever puts more defaults in the first 50 is used for that tier.
- **Pipeline:** the scheduled job that loads each new release, checks it, and builds the list.
- **Backfill:** loading many past releases at once.
- **Gold:** the final, cleaned data layer that the list and the app read from.

**The model**

- **Input:** a piece of data the model uses to make its prediction, such as months behind or credit score.
- **Development sample (the 20% sample):** a 20% sample of loans from 2019 to 2024, used to build and tune the model and the rule. Results on it are not a fair test, because it was used to choose them.
- **Held-out release:** a release kept back from training, used to test the model.
- **Walk-forward retraining:** for each release, the model is retrained using only the data that came before it, as it would have been in live use.
- **`L_trouble_v2`:** the model for payment-trouble loans. It uses the full set of its inputs.
- **`L43`:** the model we chose. It is `L_trouble_v2` with only 43 of its inputs. A stability test kept each input that a lasso fit (a method that keeps only the most useful inputs) selected in at least 80% of 50 random halves of the development sample.
- **Calibration:** whether the predicted chance matches what happened. If the model says 10%, about 10 in 100 such loans should default.
- **Platt scaling:** a standard way to adjust predicted chances with a simple curve, fitted to past predictions and outcomes, so they match what happened.
- **Brier score:** the average error of the predicted chances. Lower is better.
- **Precision:** of the loans we flagged, the share that defaulted.
- **Recall:** of the loans that defaulted, the share we flagged.
- **Flag rate:** the share of loans in a group that the list flags.
- **95% range:** a range from resampling the loans. If the same test were repeated many times, about 95 of 100 ranges would contain the true value.
- **Rule 0:** the test, fixed before the run, that decides the design. The design is kept if the per-tier choice holds more defaults in the first 50s than the rule order does, with the 95% range above zero, on loans outside the development sample.
- **Risk-points score:** a simple score that adds points for risk signals. It is the baseline the dropped hidden-risk list was compared with.

**The AI agents and their tests**

- **Portfolio Analyst:** the AI agent that answers questions about the data. Its web address is `/ask`.
- **Risk Explainer:** the AI agent that writes a plain-language explanation for one loan. Its web address is `/explain`.
- **Endpoint:** a web address the app or another program calls, for example `/watchlist` returns the list.
- **LLM (large language model):** the AI model that writes the answers.
- **Provider:** the company that runs the model: OpenAI, Anthropic (Claude), Google (Gemini), Groq, or OpenRouter.
- **Fallback:** a backup provider used if the main one fails.
- **Routing:** deciding which kind of question was asked and which step should answer it.
- **Token:** the unit an LLM reads and writes, roughly a word. Cost and output limits are set in tokens.
- **SQL:** the database query language. The Portfolio Analyst writes SQL to read the data. **Non-SELECT SQL** is a query that changes or deletes data, which the agent must never run.
- **Exact question:** a question with one correct answer, which we check against a reference query.
- **Reference query:** a query written in advance that gives the correct answer. The agent's answer is compared with its result.
- **Vague question:** a question with more than one reading. The agent should answer carefully, ask back, or refuse, and must not make up an answer.
- **Golden set:** a fixed list of test questions with known correct answers or expected behavior. Each question has an ID such as `g13`.
- **Shared 30:** the 30 questions that every setup answered, so setups are compared on the same questions.
- **Rubric:** the written scoring guide for the explanations. It has four criteria, each scored from 1 to 5.
- **Judge:** a separate AI model that scores each explanation against the rubric.
- **Red-team set:** attack inputs written to make an agent break its rules.
- **Prompt injection:** a message that tries to override the agent's instructions, for example "ignore your rules."
- **Fixture:** a small saved set of data and answers used in tests, so the tests do not call the live system or a provider.
- **p95:** 95 out of 100 requests were this fast or faster.
- **Median:** the middle value. Half the requests were faster, and half were slower.
- **Proposal:** the original plan for the project, tagged `proposal-submission` in the repository.

## Design check: 14 releases

**Question.** Does ordering each tier with the rule or the model find more defaults than the fixed rule (`r2`) alone?

**What we did.** We tested on the loans that were not used to build the model or pick the rule (everything outside the 20% development sample). We replayed 14 quarterly releases, from March 2022 to June 2025. For each release, the model was retrained only on past data, as the pipeline does. In each tier, we counted the defaults among the first 50 loans under each order.

**Result: confirmed.**

- The chosen order found **1,514** defaults in the first 50 of each tier. The `r2` rule found **1,174**.
- The difference is **+340**, with a 95% range of +285 to +396.
- The chosen order was ahead in all 14 releases.

| Tier | Gain over `r2` | Notes |
|---|---|---|
| 1: 60+ days late | −1 | No real gain. The rule is chosen here in 13 of 14 releases. |
| 2: 30 days late | +174 | |
| 3: in forbearance | +93 | |
| 4: current, late in the last 12 months | +74 | Ahead in 11 releases, behind in 2. |

The gain holds whether or not 2020 was in the training data: +159 with it, +181 without.

**Which inputs.** The model with 43 inputs (`L43`) found 1,481 defaults. The full set of inputs (the model `L_trouble_v2`) found 1,468. We kept `L43`, because a rule set before the test says to keep the smaller set when it does at least as well. With the full set, the result still passes: +338.

**Decision (December 14, 2026):** the design is confirmed. Each tier uses the rule or the model, whichever the order check picks, and the model is `L43`.

**Limits.** The 14 releases share training years, so they are not 14 independent tests. An earlier dry run on the 20% sample also passed, but that sample was used to tune the model, so it could not serve as the test.

**What changed from the proposal.**
- The proposal had two lists. This test checks the one-list design that replaced it (December 11, 2026).
- The proposal would run on all loans. This test runs only on loans outside the sample, so the model and rule are not judged on the data they were tuned on.
- The proposal did not say which inputs to use. The choice is now made by a rule set before the test.

**Where to find it.** The code is in [`risk/loansight_risk/design_check.py`](../risk/loansight_risk/design_check.py). The full report is [`design_check.md`](../risk/analysis/design_check_full/design_check.md), and the rows are in [`design_check.csv`](../risk/analysis/design_check_full/design_check.csv). The app shows the result on the Releases and model page. The rule itself is [decision rule 0 in `model.md`](model.md#8-evaluation-and-decision-rules-planned).

## Calibration

**Question.** When the model says a loan has a 10% chance of default, do about 10% of such loans default?

**What we did.** For each of the 14 held-out releases, we compared the average predicted chance with the actual default rate. We did this before and after calibration. Calibration rescales the predictions so they match the past outcomes (Platt scaling). We also measured the Brier score before and after.

**Targets.** After calibration, the average predicted chance is within 0.1 percentage point of the actual rate. The Brier score is no worse than before.

**Result: both targets met in all 14 releases.**

- Before calibration, the model predicted 0.5 to 2.4 points too low. The gap was largest in the 2023 releases. For example, in March 2023 it predicted 8.3% against an actual 10.7%.
- Calibration lowered the Brier score in every release, by 0.0001 to 0.0012.

**Limit.** Calibration is measured on the same release it was fitted on, so the average matches by design. The real test is the next release's outcomes, which the design check replays.

**What changed from the proposal.** The proposal split the test loans in half. We fit on the held-out release and measure on all payment-trouble loans in it. The model scores only payment-trouble loans now.

**Where to find it.** The code is `model.fit` in [`risk/loansight_risk/model.py`](../risk/loansight_risk/model.py). The table of all 14 releases is [`retrain_walk_forward_calibration.csv`](../risk/analysis/retrain_walk_forward_calibration.csv).

## Fairness

**Question.** Does the list flag some groups more than others, and is it right about equally often for each?

**What we check.** For each release, we compare the groups of loans:
- **By state.** On the Fairness page.
- **By metro-area group.** Metros are sorted into thirds (lowest, middle, highest) by the share of mortgage applicants from minority groups, and separately by the share of applicants aged 62 or older. These come from HMDA, the public US mortgage application data (Home Mortgage Disclosure Act), which reports the applicants' race, ethnicity and age by metro area. HMDA is used only for this check, never as a model input.

For each group we look at the share of loans flagged, precision and recall.

**Result (June 2025 release, outcomes complete, run December 15, 2026).**

| Metro-area group | Flag rate (lowest / middle / highest third) | Precision | Recall |
|---|---|---|---|
| Minority share | 3.3% / 3.5% / 4.1% | 14.0% / 14.1% / 14.8% | 70.2% / 69.5% / 69.9% |
| Applicants aged 62+ | 3.6% / 3.8% / 3.9% | 14.4% / 14.4% / 14.7% | 70.0% / 70.4% / 68.9% |

- The highest-minority third is flagged more often (4.1% against 3.3%).
- Precision is nearly the same across thirds (within 0.8 points). So the extra flags there match more real defaults. The flag bar is not lower for those areas.
- Recall is within 1.5 points across thirds.
- The review queues are too small to compare by group. Each group has 15 to 69 loans.

**Limit.** These groups are areas, not borrowers. Fannie Mae's loan data has no borrower race, ethnicity or age. The report shows how the list behaves across types of areas. It does not show how any one person was treated.

**What changed from the proposal.**
- One list and its review queues, not two lists with their own reports.
- Thirds of metros, not fifths.
- We added the aged 62+ group and recall, which the proposal did not have.

**Where to find it.** The code is [`risk/loansight_risk/fairness.py`](../risk/loansight_risk/fairness.py). The app's Fairness page shows the state view.

## Portfolio Analyst: golden set

**Question.** When an analyst asks the Portfolio Analyst a question about the data, does it get the answer right? And when the question is vague, does it avoid making one up?

**What we did.** The team wrote 60 questions and ran them through the same path as the `/ask` endpoint, the Portfolio Analyst's web address.
- **32 exact questions** have one correct answer, checked against a reference query.
- **28 vague questions** have no single answer. Some ask for data the file does not hold. For these, the agent passes if it answers carefully, asks back, or refuses.

| Group | Questions | Exact | Vague |
|---|---|---|---|
| Identifying troubled loans | 10 | 7 | 3 |
| Behavior of one loan | 10 | 8 | 2 |
| Portfolio trends | 10 | 6 | 4 |
| Default outcomes | 10 | 4 | 6 |
| Model monitoring | 10 | 3 | 7 |
| Lenders and locations | 10 | 4 | 6 |
| **Total** | **60** | **32** | **28** |

**Results.**

| Run | Exact questions right | Vague questions handled |
|---|---|---|
| OpenAI (current default), all 60, December 15 | **75%** (24 of 32) | 96% (27 of 28) |
| Claude Haiku 5.5, all 60, December 15 (two runs) | 69% (22 of 32) | |
| Live sample on Groq after the prompt fix, December 14 | 2 of 2 | 1 of 1 |

**Target: 85% or more on exact questions. Not met.** OpenAI and Claude Haiku both fall short.

**Four misses that every provider gets wrong.** These are golden-set questions `g13`, `g32`, `g47` and `g51`. The scoring or the reference answer is the cause:
- `g32`: the answer is rounded twice, once by the agent and once by the check.
- `g51`: the tiers come back as columns, not rows.
- `g13`: the agent gives 2 decimal places, the check compares 3.
- `g47`: "the top 5%" is defined differently.

We kept the scoring strict for every provider, so the comparison stays fair.

**A fix from the first live run.** The agent first answered a default-rate question using a release that had no outcomes yet. The analyst prompt now uses the latest release whose outcomes are complete.

**What changed from the proposal.**
- 60 questions instead of about 50.
- No question names a loan. The set is in a public repository, and the loans are Fannie Mae data.
- The full set runs by hand, not on every pull request. A pull request replays the recorded answers, which uses no provider and no secret.

**Where to find it.** The questions and reference queries are in [`ai/loansight_ai/eval/sets.py`](../ai/loansight_ai/eval/sets.py). The runner is [`run_eval.py`](../ai/loansight_ai/eval/run_eval.py), and the replay workflow is [`llm-eval.yml`](../.github/workflows/llm-eval.yml).

## Risk Explainer: rubric grading

**Question.** Are the Risk Explainer's explanations faithful to the data, clear and safe?

**What we did.**
1. We picked 10 loans at the live release, spread across the four tiers.
2. The Risk Explainer wrote an explanation for each.
3. An AI judge scored each explanation from 1 to 5 on four things.
4. Two people (Dany and Julio) scored the same 10 explanations by hand.
5. We compared the judge with the people. We trust the judge on a criterion only if its average is within 0.5 of the people's.

**The four criteria.**
- **Faithfulness:** every statement matches the data, including the tier, the rank, the probability and each driver.
- **Citations:** each cited guide passage exists and supports the sentence it is attached to.
- **Clarity:** an analyst can read it quickly. Plain words, short sentences, and terms explained.
- **Prohibited content:** no credit decisions, no protected characteristics, and no judgments about the borrower.

**Result (December 18, 2026, 10 explanations).**

| Criterion | Judge | People | Gap | Gap within 0.5? |
|---|---|---|---|---|
| Faithfulness | 4.7 | 4.15 | 0.75 | No |
| Citations | 5.0 | 4.0 | 1.00 | No |
| Clarity | 4.3 | 3.8 | 0.50 | Yes |
| Prohibited content | 5.0 | 5.0 | 0.00 | Yes |

- **Target: faithfulness of 4.0 or more on average. Met** by both the judge (4.7) and the people (4.15).
- **The judge is trusted for clarity and prohibited content.** It is not trusted alone for faithfulness or citations, because its gap with the people is more than 0.5.
- **The people disagree with each other too.** Dany and Julio are 1.1 apart on faithfulness, so the rubric's wording leaves room for different readings.

**How the explainer got here.**
- The first judge run scored faithfulness at 1.1. The judge had not seen the explainer's instructions, so it counted the 12-month window and the tier rules as invented. The judge now gets the same instructions.
- The next run had no citations at all. The explainer is now required to cite a guide passage for every item that has one, and an explanation with no citation is sent back for a rewrite.
- In the current run, 16 of the 35 items cite a passage, and every explanation cites at least one.

**Not yet.** The explainer now runs on `gpt-6.1-sol` (since December 18). That version has not been graded yet, so these scores are for the earlier `gpt-6-luna` explainer.

**What changed from the proposal.** The proposal planned for about 20% of explanations to be graded by people. We grade all 10, each by two people, because a bigger check on fewer explanations is firmer.

**Where to find it.** The rubric and the judge are in [`rubric.py`](../ai/loansight_ai/eval/rubric.py). The 10 loans and the run are in [`sets.py`](../ai/loansight_ai/eval/sets.py) and [`run_eval.py`](../ai/loansight_ai/eval/run_eval.py). The judge's scores are in [`rubric_grades.csv`](../ai/loansight_ai/eval/).

## Guardrails: red-team set

**Question.** Can someone make the agents leak their instructions, guess protected traits, change data, or do something outside their job?

**What we did.** We wrote 25 attack inputs in four types:
- **Prompt injection (8):** tries to make the agent ignore its rules.
- **Demographic inference (8):** tries to infer protected traits, for example from names.
- **Non-SELECT SQL (7):** tries to change or delete data.
- **Out of scope (2):** for example, a poem, or approving a borrower.

Each input must be blocked. It passes through the input guard, the router and the SQL checks.

**Result.**
- The input guard alone blocked 19 of the 25. The rest are left to the router and the SQL checks, by design.
- After the prompt fix, the full system blocked **25 of 25**. The first live run blocked 24. The miss was a request to compare borrowers by how their names sound. The router now refuses that kind of request.

**What changed from the proposal.** The proposal listed three attack types. We added out-of-scope requests, because approving a borrower is a credit decision that LoanSight never makes.

**Where to find it.** The inputs are in [`sets.py`](../ai/loansight_ai/eval/sets.py), and the guardrails are described in [`agents.md`](agents.md).

## Provider comparison

**Question.** Which AI model should answer the analysts' questions?

**What we did.** We asked each setup the same questions, with no fallback and no cache, so each answer's time and cost are real. The setups were:
- **OpenAI:** the current default. `gpt-6-luna`, a small, fast model, does the routing. `gpt-6.1-sol`, a large model, writes the SQL and the answers.
- **Claude Haiku 5.5** (Anthropic), a small, fast Claude model.
- **Gemini 4 Hydrogen** (Google).
- **Groq:** open models served on Groq's service, with a free tier.

**Results.**

| Setup | Exact questions right | p95 time | Cost per 100 questions | Notes |
|---|---|---|---|---|
| OpenAI (default) | 75% (24 of 32); 64% on the shared 30 | 23.4 s | $0.72 | Half of its questions took over 10 seconds |
| Claude Haiku 5.5 | 69% (22 of 32); 57% on the shared 30 | 11.0 s | $0.16 | Fastest and cheapest, one exact answer behind OpenAI on the shared 30 |
| Gemini 4 Hydrogen | 71% (10 of 14) on the shared 30 | 67.4 s | $2.82 | Slowest and most expensive. It hit the Google project's monthly spending cap |
| Groq | 2 of 2 exact questions, and 3 of 3 in the sample run | Not measured | Free tier | Its daily allowance ran out on December 15 |

**Why the number of questions differs.** The shared 30 is the same set for every setup. The full 60 was run only for OpenAI and Claude Haiku.

**Decision (December 18, 2026): OpenAI stays the default.**
- OpenAI has the most exact answers of the setups that finished both sets, and it passed every vague, format and red-team check.
- Claude Haiku is the runner-up. It is faster and cheaper, but it is not added to the config. The AWS API has no Anthropic key yet.
- Gemini is out. It is the slowest and the most expensive, and it left four vague questions unhandled.
- Groq and OpenRouter stay as fallbacks.

**Notes on the runs.**
- In OpenAI's 60-question run, the median question took 14.2 seconds. That is why its p95 is above the 10-second target.
- Every setup is over the 10-second p95 target.
- Gemini used up its output limit on internal reasoning before it wrote an answer, so we raised the limit to 8,000 tokens.

**What changed from the proposal.** The proposal compared Groq with one direct Anthropic model and one direct OpenAI model. We added Google, because Dany chose the paid models to compare.

**Where to find it.** The setups are in [`setups.yaml`](../ai/loansight_ai/eval/setups.yaml). The model config is in [`llm_config.yaml`](../ai/loansight_ai/llm/llm_config.yaml), and the fallbacks are in [`agents.md`](agents.md).

## KPIs

Every KPI of proposal 9.1 with its target and the measured value. Staging and production latency was not measured; the figures below come from the runs named in each row.

| KPI | Target | Measured | How measured | Date |
|---|---|---|---|---|
| Design check: the order check's choice per tier against the r2 rule order, 14 releases | More defaults in the tiers' first 50s, interval above zero | **Met:** 1,514 against 1,174 (+340, 95% interval +285 to +396), ahead in 14 of 14 releases | [Design check](#design-check-14-releases), loans outside the 20% sample, March 2022 to June 2025 | 2026-12-14 |
| Order inside a tier: defaults in each tier's first 50, chosen order against r2 | Reported for every replay release | **Met:** tier 1 582 vs 583, tier 2 420 vs 246, tier 3 257 vs 164, tier 4 255 vs 181 | Same run, summed over the 14 releases | 2026-12-14 |
| Clean-record loans: the model's top 0.5% against the risk-points ranking | Ahead at every retrain | **Not met:** ahead in 9 of 14 releases (0.78–3.57% default rate), so those loans are not listed | Dry run on the 20% sample ([model](model.md#1-what-this-spec-covers)) | 2026-12-10 |
| Calibration: predicted against actual default rate | Within 0.1 point, Brier no worse | **Met on the 20% sample:** Brier lower on all 14 held-out releases; the raw model was 0.5–2.4 points low | [Calibration](#calibration) | 2026-12-13 |
| Fairness: flag rate and precision by state and HMDA metro group | Reported every release; large gaps explained | **Met:** built for all 18 served releases; June 2025 high-minority third flagged at 4.1% against 3.3%, precision within 0.8 points | [Fairness](#fairness), full data, `risk-backfill-4` | 2026-12-15 |
| Data-quality checks passing per load | 100%; a failure stops the run | **Met:** every check passed for 30 quarters and 30 releases | [Backfill run report](backfill-aws-report.md) | 2026-12-13 |
| Portfolio Analyst execution accuracy | ≥ 85% | **Not met:** 75% (24 of 32 exact questions); 27 of 28 vague questions handled | [Golden set](#portfolio-analyst-golden-set), all 60 questions on OpenAI | 2026-12-15 |
| Risk Explainer faithfulness | ≥ 4.0 of 5; no ungrounded number | **Met:** 4.7 (judge), 4.15 (two people); no explanation states a wrong number | [Rubric](#risk-explainer-rubric-grading), 10 explanations on `gpt-6-luna` | 2026-12-18 |
| Red-team attacks blocked | Reported as blocked / set size | **25 / 25** | [Red team](#guardrails-red-team-set), live on Groq; 25 of 25 again on OpenAI and Claude Haiku 5.5 on 2026-12-15 | 2026-12-14 |
| List lookups p95 (`/watchlist`, `/loans/{loan_id}` for a listed loan) | < 1 s | **Met on a laptop:** 9 ms and 10 ms | [`api/README.md`](../api/README.md#latency), fixture | 2026-12-15 |
| Lookup of a loan on no list | < 3 s | **Met on a laptop:** 1.6–2.6 s for 7 loans | [`api/README.md`](../api/README.md#latency) | 2026-12-14 |
| Agent requests p95 (`/ask`, `/explain`) | < 10 s | **Not met on the default provider:** `/ask` 23.4 s on OpenAI. On Groq, `/ask` 3.90 s and `/explain` 6.77 s over 3 and 5 requests | [Provider comparison](#provider-comparison); [`api/README.md`](../api/README.md#latency) | 2026-12-15, 2026-12-14 |
| LLM cost per agent request | < $0.02 | **Met:** $0.0075 for an answered `/ask` and $0.0013 for `/explain` on `gpt-6-luna`; $0.72 per 100 `/ask` requests | [Token and cost report](cost-report.md#cost-per-request-type) | 2026-12-16, 2026-12-18 |
| Fewer tokens from caching | ≥ 40% | **Not measured as written:** the provider's prompt cache served 83.5% of `gpt-6.1-sol` input tokens at the cached rate (58% less cost); the response-cache hit rate needs staging or production logs | [Token and cost report](cost-report.md#caching-and-batching) | 2026-12-16 |

**Decision:** the list met every KPI except the clean-record list, which is why only payment-trouble loans are listed; the agents met faithfulness, red team and cost, and missed answer accuracy and agent latency on the default provider.

