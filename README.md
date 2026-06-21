# emd-harness

A portable [Codex](https://openai.com/codex) / [Claude Code](https://docs.anthropic.com/en/docs/claude-code/overview) skill for adding **EMD feedback control** to AI harnesses, agent workflows, and eval-fix loops.

EMD is a symbolic generalization of a PID controller for iterative agent loops:

- **Error (P)** — the current structured failure signal: what is wrong now.
- **Memory (I)** — a leaky integral of recurring failures and unresolved bias: what keeps happening.
- **Delta (D)** — the change since the last iteration: what the last action actually did.

Instead of routing the next agent action on a single pass/fail boolean — or dumping full logs into the next prompt — EMD distills each iteration into a compact, deterministic state that biases the next decision and remembers what already failed.

## What it does

When invoked, the skill helps you:

- **Map** an existing loop (plant, sensors, actuators, objective, iteration boundary) onto the EMD pattern.
- **Replace** raw pass/fail with normalized, comparable error vectors and a dominant-error pick.
- **Accumulate** recurring failures into a leaky-integral memory with decay, recurrence counts, and consecutive-failure tracking — so the harness escalates instead of looping.
- **Detect** regressions, improvements, and responsiveness (`monotonic_wrong`, `none`, ...) between iterations.
- **Route** the next action with a guidance layer: patch the implementation before tuning, switch strategy on stagnation/windup, tune when the failure is cleanly tunable, hold when passing.
- **Render** a compact prompt block for the planner / diagnoser / generator / reviser instead of raw logs.
- **Verify** with tests that repeated failures and regressions genuinely change future decisions.

The deliverable is a per-iteration EMD state (JSON + a prompt block) wired into your decision and generation prompts. The skill bundles a standalone, dependency-free Python reference implementation so the state math is reused, not re-derived.

## Coverage

References are scoped so you only read what your task needs.

| Topic | Resource |
|---|---|
| Full pattern: loop mapping, schema, per-term field guides, decision-routing rules, prompt block, persistence, verification checklist, anti-patterns | [references/emd-pattern.md](references/emd-pattern.md) |
| Runnable reference implementation: builds the EMD state (Error/Memory/Delta + guidance + compact prompt) from a list of `Observation`s | [scripts/emd_state.py](scripts/emd_state.py) |
| Smoke test: normalization, recurrence/decay, regression/improvement, guidance routing, prompt stability | [scripts/test_emd_state.py](scripts/test_emd_state.py) |

## Minimal usage

```python
from emd_state import Metric, Observation, build_emd_state

history = [
    Observation(1, score=0.30, passed=False, failure_labels=["overshoot"],
                metrics=[Metric("overshoot_pct", actual=18.0, target=5.0, direction="max")]),
    Observation(2, score=0.42, passed=False, failure_labels=["overshoot"],
                metrics=[Metric("overshoot_pct", actual=13.0, target=5.0, direction="max")]),
]

state = build_emd_state(history, responsiveness="monotonic_wrong")
print(state["prompt"])                       # compact block -> next LLM prompt
print(state["guidance"]["primary_action_bias"])  # -> route the next action
```

## Install

The skill is a folder containing `SKILL.md`, `references/`, and `scripts/`. Install the same folder in the skill directory for the agent you use.

### [Codex](https://openai.com/codex)

User-level install on Windows PowerShell:

```powershell
$root = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$env:USERPROFILE\.codex" }
New-Item -ItemType Directory -Force (Join-Path $root "skills") | Out-Null
git clone https://github.com/swangneu/emd-harness (Join-Path $root "skills\emd-harness")
```

macOS / Linux:

```bash
root="${CODEX_HOME:-$HOME/.codex}"
mkdir -p "$root/skills"
git clone https://github.com/swangneu/emd-harness "$root/skills/emd-harness"
```

Restart Codex, then describe an iteration-feedback task or invoke the skill explicitly with `$emd-harness`.

### [Claude Code](https://docs.anthropic.com/en/docs/claude-code/overview)

Project-level install (this repo only, commits to git):

```text
your-project/
|-- .claude/
|   `-- skills/
|       `-- emd-harness/      contents of this repo
`-- ...
```

User-level install on Windows PowerShell:

```powershell
git clone https://github.com/swangneu/emd-harness "$env:USERPROFILE\.claude\skills\emd-harness"
```

macOS / Linux:

```bash
git clone https://github.com/swangneu/emd-harness ~/.claude/skills/emd-harness
```

Restart Claude Code, then type `/emd-harness`; the skill name should appear in the slash-command list. Claude Code can also invoke it automatically when you describe an iteration-feedback or eval-fix-loop task.

### Compatibility notes

- `SKILL.md` is the shared skill manifest used by both Codex and Claude Code.
- `agents/openai.yaml` is Codex UI metadata. Claude Code can ignore it safely.
- The Python scripts and reference docs are standalone and do not depend on either agent.

## Use without a skill runner

`scripts/emd_state.py` is standalone and stdlib-only (Python 3.10+). Import it directly, or run it for a demo:

```bash
python scripts/emd_state.py        # prints a sample EMD state + prompt block
python scripts/test_emd_state.py   # runs the smoke test
```

The reference markdown under [references/](references/) defines the full pattern, schema, decision rules, and verification checklist.

## Repo layout

```text
emd-harness/
|-- SKILL.md                     Shared Codex/Claude skill manifest
|-- agents/
|   `-- openai.yaml              Codex UI metadata
|-- README.md                    This file
|-- LICENSE                      MIT
|-- references/
|   `-- emd-pattern.md           Full pattern: schema, decision rules, prompt block, checklist
`-- scripts/
    |-- emd_state.py             Standalone EMD state builder (Error/Memory/Delta + guidance)
    `-- test_emd_state.py        Smoke test for the state builder
```

## Requirements

- Python 3.10 or newer for the scripts. No third-party dependencies.

## Scope and verification

- EMD is a **routing and feedback** pattern. It biases the next action and remembers recurring failures; it does **not** replace tests, evals, or hard safety/correctness constraints, and must never silently override them.
- Treat Delta as a short-horizon trend signal, not as causal proof. Smooth it or require repeated evidence before making irreversible decisions.
- Drop or reset Memory when the objective or plant changes materially, so stale early-run bias does not dominate.
- Run [`scripts/test_emd_state.py`](scripts/test_emd_state.py) after edits.

## Contributing

Issues and pull requests welcome. Priority targets:

1. Adapters that build `Observation`s from common harness outputs (pytest, eval frameworks, CI logs).
2. A responsiveness-estimation helper from action/metric history.
3. Persistence and run-trace examples (writing/reading `emd_report.json`).
4. Worked examples for non-control domains (prompt optimization, agentic code-fix loops).

## License

[MIT](LICENSE).
