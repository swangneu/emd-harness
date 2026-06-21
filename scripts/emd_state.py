"""Build an Error / Memory / Delta (EMD) feedback state for an AI harness loop.

Standalone and stdlib-only so it can be dropped into any iterative agent
workflow (eval-fix loops, controller synthesis, prompt optimization, etc.).
EMD is a *symbolic* generalization of a PID controller, not a numeric one:

    Error  (P) -- the current normalized failure vector: what is wrong now.
    Memory (I) -- a leaky integral of recurring failures: what keeps happening.
    Delta  (D) -- the change since the last iteration: what the last action did.

Adapt the field names to your harness, but keep the three time scales explicit.
The output is a plain dict (JSON-serializable) plus a compact `prompt` string
meant to be injected into planner / diagnoser / generator / reviser prompts.

Run `python test_emd_state.py` after editing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

DEFAULT_DECAY = 0.65          # leak factor for the Memory integral (0..1)
REGRESSION_EPS = 0.05         # min normalized-error rise to flag a regression
RECURRENCE_MIN = 2           # appearances before a failure label is "recurring"
STAGNATION_LIMIT = 2         # stagnant iterations before escalating strategy
CONSECUTIVE_LIMIT = 3        # consecutive recurrences before escalating strategy

Direction = Literal["max", "min"]
Responsiveness = Literal[
    "insufficient_data", "none", "monotonic_correct", "monotonic_wrong", "noisy", "unknown"
]


@dataclass
class Metric:
    """One measured quantity compared against its requirement.

    direction="max": ``actual`` must stay <= ``target`` (e.g. overshoot, latency).
    direction="min": ``actual`` must stay >= ``target`` (e.g. efficiency, accuracy).
    """

    name: str
    actual: float
    target: float
    direction: Direction = "max"


@dataclass
class Observation:
    """A single iteration's sensor reading."""

    iteration: int
    score: float
    passed: bool
    failure_labels: list[str] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    # Signals that the harness/tooling itself is broken (invalid output, tool
    # error, missing logs). These should be fixed BEFORE any tuning.
    implementation_signals: list[str] = field(default_factory=list)


def build_emd_state(
    observations: list[Observation],
    *,
    decay: float = DEFAULT_DECAY,
    stagnant_iterations: int = 0,
    responsiveness: Responsiveness = "unknown",
) -> dict[str, Any]:
    """Build the EMD state from an ordered history (oldest first).

    The final element of ``observations`` is treated as the current iteration.
    ``responsiveness`` is supplied by the harness from its own action->metric
    sensitivity probe; leave it "unknown" if no probe exists yet.
    """
    if not observations:
        raise ValueError("observations must contain at least the current iteration")

    current = observations[-1]
    previous = observations[-2] if len(observations) >= 2 else None

    current_errors = _metric_errors(current)
    dominant = _dominant_error(current_errors)
    recurring = _recurring_failures(observations)
    derivative = _derivative(previous, current, responsiveness)
    guidance = _guidance(
        current=current,
        dominant=dominant,
        recurring=recurring,
        derivative=derivative,
        stagnant_iterations=stagnant_iterations,
    )

    state: dict[str, Any] = {
        "iteration": current.iteration,
        "error": {
            "score": _finite_or_zero(current.score),
            "passed": bool(current.passed),
            "failure_labels": _dedupe(current.failure_labels),
            "implementation_signals": _dedupe(current.implementation_signals),
            "metric_errors": current_errors,
            "dominant_error": dominant,
        },
        "memory": {
            "decay": decay,
            "recurring_failures": recurring,
            "integral_metric_errors": _leaky_integral(observations, decay),
            "stagnant_iterations": int(stagnant_iterations),
        },
        "delta": derivative,
        "guidance": guidance,
    }
    state["prompt"] = render_prompt(state)
    return state


def _metric_errors(obs: Observation) -> dict[str, dict[str, Any]]:
    errors: dict[str, dict[str, Any]] = {}
    for metric in obs.metrics:
        normalized = normalized_error(metric.actual, metric.target, metric.direction)
        if normalized is None:
            continue
        errors[metric.name] = {
            "actual": float(metric.actual),
            "target": float(metric.target),
            "normalized_error": normalized,
            "direction": metric.direction,
            "status": "failing" if normalized > 0 else "passing",
        }
    return errors


def normalized_error(actual: float, target: float, direction: Direction) -> float | None:
    """Normalize a requirement gap to a unitless, comparable error (0 == met)."""
    if not _is_finite(actual) or not _is_finite(target) or target == 0:
        return None
    scale = max(abs(target), 1e-12)
    if direction == "max":
        return round(max(0.0, (actual - target) / scale), 6)
    return round(max(0.0, (target - actual) / scale), 6)


def _dominant_error(errors: dict[str, dict[str, Any]]) -> dict[str, Any]:
    failing = [
        (name, payload)
        for name, payload in errors.items()
        if float(payload["normalized_error"]) > 0
    ]
    if not failing:
        return {}
    name, payload = max(failing, key=lambda item: float(item[1]["normalized_error"]))
    return {
        "metric": name,
        "normalized_error": payload["normalized_error"],
        "actual": payload["actual"],
        "target": payload["target"],
    }


def _leaky_integral(observations: list[Observation], decay: float) -> dict[str, float]:
    """Decayed running sum of normalized errors -- the Memory integral term."""
    acc: dict[str, float] = {}
    for obs in observations:
        errs = _metric_errors(obs)
        for name, payload in errs.items():
            acc[name] = acc.get(name, 0.0) * decay + float(payload["normalized_error"])
        for name in list(acc):
            if name not in errs:  # metric absent this round -> just leak
                acc[name] *= decay
    return {name: round(value, 6) for name, value in acc.items() if value > 1e-9}


def _failure_set(obs: Observation) -> list[str]:
    return _dedupe([*obs.failure_labels, *obs.implementation_signals])


def _recurring_failures(observations: list[Observation]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    last_seen: dict[str, int] = {}
    for idx, obs in enumerate(observations):
        for label in _failure_set(obs):
            counts[label] = counts.get(label, 0) + 1
            last_seen[label] = idx

    recurring: list[dict[str, Any]] = []
    for label, count in counts.items():
        if count < RECURRENCE_MIN:
            continue
        consecutive = 0
        for obs in reversed(observations):
            if label in _failure_set(obs):
                consecutive += 1
            else:
                break
        recurring.append(
            {
                "label": label,
                "count": count,
                "consecutive": consecutive,
                "last_seen_iteration": observations[last_seen[label]].iteration,
            }
        )
    recurring.sort(key=lambda item: (-item["consecutive"], -item["count"], item["label"]))
    return recurring


def _derivative(
    previous: Observation | None,
    current: Observation,
    responsiveness: Responsiveness,
) -> dict[str, Any]:
    metric_error_delta: dict[str, float] = {}
    regressions: list[str] = []
    improvements: list[str] = []
    score_delta = 0.0

    if previous is not None:
        score_delta = round(_finite_or_zero(current.score) - _finite_or_zero(previous.score), 6)
        prev_errors = _metric_errors(previous)
        curr_errors = _metric_errors(current)
        for name in sorted(set(prev_errors) | set(curr_errors)):
            prev_val = float(prev_errors.get(name, {}).get("normalized_error", 0.0))
            curr_val = float(curr_errors.get(name, {}).get("normalized_error", 0.0))
            delta = round(curr_val - prev_val, 6)
            if abs(delta) > 1e-9:
                metric_error_delta[name] = delta
            if delta > REGRESSION_EPS:
                regressions.append(name)
            elif delta < -REGRESSION_EPS:
                improvements.append(name)

    unstable = bool(score_delta < -0.01 or regressions or responsiveness == "monotonic_wrong")
    return {
        "score_delta": score_delta,
        "metric_error_delta": metric_error_delta,
        "regressions": regressions,
        "improvements": improvements,
        "responsiveness": responsiveness,
        "unstable_or_regressing": unstable,
    }


def _guidance(
    *,
    current: Observation,
    dominant: dict[str, Any],
    recurring: list[dict[str, Any]],
    derivative: dict[str, Any],
    stagnant_iterations: int,
) -> dict[str, Any]:
    biases: list[str] = []
    guardrails: list[str] = []
    responsiveness = derivative.get("responsiveness", "unknown")
    max_consecutive = max((item["consecutive"] for item in recurring), default=0)

    if current.implementation_signals:
        biases.append("patch_implementation")
        guardrails.append("Resolve implementation/tool/signal validity before changing parameters.")
    if responsiveness == "monotonic_wrong":
        biases.append("patch_implementation")
        guardrails.append("Stop retuning when the primary knob moves the metric the wrong way; check sign, scaling, wiring, or objective.")
    elif responsiveness == "none":
        biases.append("switch_strategy")
        guardrails.append("Parameter changes are not moving the primary metric; prefer a structural change.")
    elif max_consecutive >= CONSECUTIVE_LIMIT or stagnant_iterations >= STAGNATION_LIMIT:
        biases.append("switch_strategy")
        guardrails.append("Repeated failures indicate integral windup; avoid another parameter-only loop.")
    elif not current.passed:
        biases.append("tune_parameters")

    if derivative.get("unstable_or_regressing"):
        guardrails.append("Inspect the last change before applying larger parameter moves.")
    if dominant:
        guardrails.append(f"Prioritize dominant current error: {dominant['metric']}.")

    biases = _dedupe(biases) or ["hold"]
    return {
        "action_biases": biases,
        "primary_action_bias": biases[0],
        "guardrails": _dedupe(guardrails),
    }


def render_prompt(state: dict[str, Any]) -> str:
    """Render a compact EMD block for injection into an LLM prompt."""
    error = state["error"]
    memory = state["memory"]
    delta = state["delta"]
    guidance = state["guidance"]

    dominant = error.get("dominant_error") or {}
    dominant_text = "none"
    if dominant:
        dominant_text = (
            f"{dominant.get('metric')} normalized_error={dominant.get('normalized_error')} "
            f"actual={dominant.get('actual')} target={dominant.get('target')}"
        )

    recurring = memory.get("recurring_failures") or []
    recurring_text = "none"
    if recurring:
        recurring_text = ", ".join(
            f"{item['label']}(count={item['count']}, consecutive={item['consecutive']})"
            for item in recurring[:4]
        )

    labels = error.get("failure_labels") or []
    return "\n".join(
        [
            "emd_feedback_state:",
            f"  E_error: score={error.get('score')}, passed={error.get('passed')}, dominant={dominant_text}",
            f"  E_failure_labels: {', '.join(labels) or 'none'}",
            f"  M_recurring_failures: {recurring_text}",
            f"  M_integral_metric_errors: {memory.get('integral_metric_errors', {})}",
            f"  M_stagnant_iterations: {memory.get('stagnant_iterations', 0)}",
            (
                "  D_delta: "
                f"score_delta={delta.get('score_delta')}, "
                f"regressions={delta.get('regressions') or 'none'}, "
                f"improvements={delta.get('improvements') or 'none'}, "
                f"responsiveness={delta.get('responsiveness')}"
            ),
            f"  guidance: primary_action_bias={guidance.get('primary_action_bias')}, guardrails={guidance.get('guardrails', [])}",
        ]
    )


def _dedupe(items: list[str]) -> list[str]:
    seen: list[str] = []
    for item in items:
        text = str(item)
        if text not in seen:
            seen.append(text)
    return seen


def _finite_or_zero(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _is_finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


if __name__ == "__main__":  # tiny demo
    import json

    history = [
        Observation(1, 0.30, False, ["overshoot"], [Metric("overshoot_pct", 18.0, 5.0, "max")]),
        Observation(2, 0.45, False, ["overshoot"], [Metric("overshoot_pct", 12.0, 5.0, "max")]),
        Observation(3, 0.42, False, ["overshoot"], [Metric("overshoot_pct", 13.0, 5.0, "max")]),
    ]
    print(json.dumps(build_emd_state(history, responsiveness="monotonic_wrong"), indent=2))
    print()
    print(build_emd_state(history, responsiveness="monotonic_wrong")["prompt"])
