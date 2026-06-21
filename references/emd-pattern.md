# EMD Pattern Reference

EMD is a feedback-control pattern for AI harnesses and iterative agent workflows.
It is inspired by PID, but its state is symbolic and structured:

- Error: current gap between observed behavior and target behavior.
- Memory: accumulated recurring failures, hypotheses, and unresolved design debt.
- Delta: change introduced by the last action or recent trajectory.

`scripts/emd_state.py` is the runnable reference implementation of everything in
this document (schema, leaky integral, recurrence/decay, delta, decision
routing, prompt block). Reuse its math and adapt the field names rather than
re-deriving the formulas.

## Contents

- [Loop Mapping](#loop-mapping) — control concept to harness concept
- [Minimal Schema](#minimal-schema) — the per-iteration EMD report
- [Error](#error) — current observation (P term)
- [Memory](#memory) — leaky integral of recurring failures (I term)
- [Delta](#delta) — change since the last action (D term)
- [Decision Rules](#decision-rules) — how to route on EMD
- [Prompt Block](#prompt-block) — compact state for the LLM
- [Persistence](#persistence) — what to store per iteration
- [Verification Checklist](#verification-checklist) — tests to add
- [Anti-Patterns](#anti-patterns) — common mistakes

## Loop Mapping

Use this mapping before designing state:

| Control concept | Harness concept |
|---|---|
| Plant | Codebase, design, model, workflow, environment |
| Sensor | Tests, evals, logs, traces, metrics, review comments |
| Error | Current structured failures and metric gaps |
| Controller | Agent harness, planner, router, or decision manager |
| Actuator | Code edit, prompt edit, config change, retry, rollback, escalation |
| State | Compact EMD report persisted per iteration |

## Minimal Schema

Use names that fit the repo, but keep the three time scales explicit.

```json
{
  "iteration": 3,
  "error": {
    "passed": false,
    "score": 0.42,
    "current_failures": ["overshoot", "settling"],
    "metric_errors": {
      "overshoot_pct": {
        "actual": 12.0,
        "target": 5.0,
        "normalized_error": 1.4,
        "direction": "max"
      }
    },
    "dominant_error": {
      "metric": "overshoot_pct",
      "normalized_error": 1.4
    }
  },
  "memory": {
    "decay": 0.65,
    "recurring_failures": [
      {"label": "overshoot", "count": 3, "consecutive": 3}
    ],
    "integral_metric_errors": {
      "overshoot_pct": 2.51
    },
    "active_hypotheses": [
      "voltage-loop-only architecture lacks damping"
    ],
    "stagnant_iterations": 2
  },
  "delta": {
    "score_delta": -0.03,
    "metric_error_delta": {
      "overshoot_pct": 0.35
    },
    "regressions": ["overshoot_pct"],
    "improvements": [],
    "responsiveness": "monotonic_wrong"
  },
  "guidance": {
    "primary_action_bias": "patch_implementation",
    "guardrails": [
      "Do not continue gain-only tuning when the primary gain worsens the metric."
    ]
  }
}
```

## Error

Error is the current observation. It should answer: what is wrong now?

Good error signals:

- Test failures grouped by category.
- Metric gaps normalized against thresholds.
- Eval dimensions such as correctness, latency, cost, safety, maintainability.
- Harness health signals such as missing logs, invalid outputs, tool failures.

Avoid:

- One Boolean pass/fail as the only signal.
- Natural-language summaries with no stable keys.
- Mixing current failures with old failures.

## Memory

Memory is the leaky integral term. It should answer: what keeps happening?

Recommended fields:

- recurring failure labels with count and consecutive count.
- decayed metric error totals.
- active hypotheses with evidence.
- tried actions, tried architectures, or tried prompts.
- known failed directions, such as "raising temperature increased hallucination".

Guardrails:

- Use decay or a bounded window.
- Cap counts or scores to avoid permanent early-run bias.
- Separate evidence from conclusions.
- Drop memory when the objective or plant changes materially.

## Delta

Delta is the derivative-like term. It should answer: what changed after the last action?

Recommended fields:

- score_delta.
- violation_count_delta.
- metric_error_delta.
- regression labels.
- improvement labels.
- sensitivity or responsiveness classification.
- last_action and last_changed_artifacts.

Useful responsiveness classes:

- insufficient_data
- none
- monotonic_correct
- monotonic_wrong
- noisy
- unknown

Delta is noisy. Smooth it or require repeated evidence before making irreversible decisions.

## Decision Rules

Use EMD as a routing prior:

```text
if error has implementation/tool/sensor invalidity:
  patch implementation or observability before tuning

elif delta.responsiveness == "monotonic_wrong":
  inspect sign, scaling, wiring, objective mismatch, or architecture

elif delta.responsiveness == "none" and memory.recurring_failures is high:
  switch strategy, architecture, prompt family, or data source

elif memory.stagnant_iterations >= threshold:
  escalate: architecture switch, rollback, active probe, or human inspection

elif error has clear tunable metric gaps and delta is not regressing:
  tune parameters or revise prompt/code locally
```

## Prompt Block

Use a compact block instead of dumping long histories.

```text
emd_feedback_state:
  E_current_error:
    score: 0.42
    dominant: overshoot_pct normalized_error=1.4 actual=12 target=5
    labels: overshoot, settling
  M_failure_memory:
    recurring: overshoot(count=3, consecutive=3)
    integral_metric_errors: {"overshoot_pct": 2.51}
    stagnant_iterations: 2
  D_trend_delta:
    score_delta: -0.03
    regressions: overshoot_pct
    responsiveness: monotonic_wrong
  guidance:
    primary_action_bias: patch_implementation
    guardrails:
      - Do not continue gain-only tuning when the primary gain worsens the metric.
```

Instruction to the LLM:

```text
Use E_current_error as the immediate symptom.
Use M_failure_memory as evidence of recurring bias, not as a transcript.
Use D_trend_delta to avoid repeating changes that regressed the system.
Treat guidance.primary_action_bias as a prior. Override it only with concrete evidence.
```

## Persistence

Persist one EMD report per iteration:

- `emd_report.json`
- `feedback_report.json`
- `iteration_feedback.json`

Also store it in the run trace so later iterations can use the last state without parsing every artifact again.

## Verification Checklist

Add focused tests:

- Current metric gaps normalize correctly against requirements.
- Repeated failure labels enter memory and increment consecutive count.
- Memory decays when a failure stops appearing.
- Delta marks regressions and improvements correctly.
- Decision routing changes after repeated stagnant failures.
- A revision output is actually carried into the next iteration.
- Prompt rendering is compact and stable.

## Anti-Patterns

Avoid these common mistakes:

- Calling the pattern PID and confusing it with a domain controller.
- Letting old memory dominate after the target changes.
- Dumping full logs into prompts instead of compact state.
- Generating a revised artifact and then discarding it next iteration.
- Treating delta from one noisy run as causal proof.
- Letting EMD replace tests, evaluation, or hard constraints.
