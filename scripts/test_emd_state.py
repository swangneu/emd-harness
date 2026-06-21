"""Smoke test for emd_state.py. Run: python test_emd_state.py

Exercises the EMD builder with synthetic iteration histories and asserts the
Error / Memory / Delta terms and the guidance router behave as designed. No
external dependencies.
"""

from __future__ import annotations

from emd_state import (
    Metric,
    Observation,
    build_emd_state,
    normalized_error,
)


def test_normalization() -> None:
    assert normalized_error(12.0, 5.0, "max") == round((12.0 - 5.0) / 5.0, 6)
    assert normalized_error(4.0, 5.0, "max") == 0.0  # within budget -> 0
    assert normalized_error(90.0, 95.0, "min") == round((95.0 - 90.0) / 95.0, 6)
    assert normalized_error(99.0, 95.0, "min") == 0.0
    assert normalized_error(float("nan"), 5.0, "max") is None
    assert normalized_error(1.0, 0.0, "max") is None  # zero target is unusable


def test_dominant_error() -> None:
    obs = Observation(
        1, 0.4, False,
        metrics=[
            Metric("overshoot_pct", 12.0, 5.0, "max"),    # err 1.4
            Metric("ripple_v_pp", 6.0, 5.0, "max"),       # err 0.2
            Metric("efficiency_pct", 99.0, 95.0, "min"),  # passing
        ],
    )
    state = build_emd_state([obs])
    assert state["error"]["dominant_error"]["metric"] == "overshoot_pct"
    assert state["error"]["metric_errors"]["efficiency_pct"]["status"] == "passing"


def test_memory_recurrence_and_decay() -> None:
    history = [
        Observation(1, 0.3, False, ["overshoot", "settling"]),
        Observation(2, 0.4, False, ["overshoot"]),
        Observation(3, 0.42, False, ["overshoot"]),
    ]
    state = build_emd_state(history)
    recurring = {item["label"]: item for item in state["memory"]["recurring_failures"]}
    # overshoot appears 3x consecutively; settling appeared once -> not recurring.
    assert recurring["overshoot"]["count"] == 3
    assert recurring["overshoot"]["consecutive"] == 3
    assert "settling" not in recurring

    # Integral of a metric that stops appearing should decay, not vanish instantly.
    decaying = [
        Observation(1, 0.3, False, metrics=[Metric("ripple_v_pp", 10.0, 5.0, "max")]),
        Observation(2, 0.6, True, metrics=[]),  # metric absent -> leak only
    ]
    integral = build_emd_state(decaying)["memory"]["integral_metric_errors"]
    assert 0.0 < integral["ripple_v_pp"] < 1.0  # 1.0 (first round) * decay


def test_delta_regression_and_improvement() -> None:
    history = [
        Observation(1, 0.50, False, metrics=[Metric("overshoot_pct", 10.0, 5.0, "max")]),
        Observation(2, 0.40, False, metrics=[Metric("overshoot_pct", 15.0, 5.0, "max")]),
    ]
    delta = build_emd_state(history)["delta"]
    assert "overshoot_pct" in delta["regressions"]
    assert delta["score_delta"] < 0
    assert delta["unstable_or_regressing"] is True

    improving = [
        Observation(1, 0.40, False, metrics=[Metric("overshoot_pct", 15.0, 5.0, "max")]),
        Observation(2, 0.70, False, metrics=[Metric("overshoot_pct", 8.0, 5.0, "max")]),
    ]
    delta2 = build_emd_state(improving)["delta"]
    assert "overshoot_pct" in delta2["improvements"]
    assert delta2["unstable_or_regressing"] is False


def test_guidance_routing() -> None:
    # Implementation signal -> patch before tuning.
    impl = Observation(1, 0.0, False, implementation_signals=["invalid_controller_output"])
    assert build_emd_state([impl])["guidance"]["primary_action_bias"] == "patch_implementation"

    # Wrong-direction response -> stop tuning, patch.
    wrong = [
        Observation(1, 0.5, False, metrics=[Metric("overshoot_pct", 10.0, 5.0, "max")]),
        Observation(2, 0.4, False, metrics=[Metric("overshoot_pct", 15.0, 5.0, "max")]),
    ]
    assert (
        build_emd_state(wrong, responsiveness="monotonic_wrong")["guidance"]["primary_action_bias"]
        == "patch_implementation"
    )

    # Repeated consecutive failures -> escalate to a structural switch.
    stuck = [Observation(i, 0.4, False, ["overshoot"]) for i in range(1, 5)]
    assert build_emd_state(stuck)["guidance"]["primary_action_bias"] == "switch_strategy"

    # A single clean tunable failure -> tune.
    tunable = Observation(1, 0.6, False, metrics=[Metric("overshoot_pct", 6.0, 5.0, "max")])
    assert build_emd_state([tunable])["guidance"]["primary_action_bias"] == "tune_parameters"

    # Passing -> hold.
    ok = Observation(1, 0.95, True, metrics=[Metric("overshoot_pct", 4.0, 5.0, "max")])
    assert build_emd_state([ok])["guidance"]["primary_action_bias"] == "hold"


def test_prompt_is_compact_and_stable() -> None:
    history = [
        Observation(1, 0.3, False, ["overshoot"], [Metric("overshoot_pct", 12.0, 5.0, "max")]),
        Observation(2, 0.42, False, ["overshoot"], [Metric("overshoot_pct", 13.0, 5.0, "max")]),
    ]
    prompt = build_emd_state(history, responsiveness="monotonic_wrong")["prompt"]
    assert "emd_feedback_state:" in prompt
    assert "E_error:" in prompt and "M_recurring_failures:" in prompt and "D_delta:" in prompt
    assert prompt == build_emd_state(history, responsiveness="monotonic_wrong")["prompt"]  # deterministic
    assert len(prompt.splitlines()) <= 9  # stays compact


def main() -> None:
    tests = [
        test_normalization,
        test_dominant_error,
        test_memory_recurrence_and_decay,
        test_delta_regression_and_improvement,
        test_guidance_routing,
        test_prompt_is_compact_and_stable,
    ]
    for test in tests:
        test()
    print(f"[PASS] emd-harness smoke test: {len(tests)} checks passed")


if __name__ == "__main__":
    main()
