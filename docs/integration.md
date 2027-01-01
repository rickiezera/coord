# Live integration test: Codex

- **Date:** 2027-01-01
- **Skill:** branch `coord-v2`, commit 2a2d8ae
- **Agent:** codex-cli 0.180.0-alpha.5.1, `codex exec --json -s workspace-write`; the machine's configuration had on-request approvals with automatic review. Coordinator `gpt-6.3-astra`; executors `gpt-6.2-sol` or the inherited model.
- **OS:** Windows 11, PowerShell shell inside Codex, Python 3.12
- **Project:** a small throwaway Python CLI with `unittest` tests, skill copied to `.agents/skills/coord`

## Results

Tokens are totals from the Codex logs, agents included, mostly cache reads.

| Scenario (command) | Result | Agents | Tokens | Peak context |
|---|---|---|---|---|
| `$coord help`, `$coord list` | Pass, with problems 1 and 2 | 0 | help 221k (97k with one copy), list 235k | 27k |
| `$coord plan <request>` | Pass: valid 3-unit plan, `check` and `ready` run, no code written | 0 | 178k | 27k |
| `$coord run <plan>` | Pass: `ready`, `claim`, 3 fresh agents (`fork_turns: "none"`), 2 in parallel, `verify` wrote evidence, stopped at the Stop; 11 tests pass | 3 | 1,268k | 40k |
| Resume: Codex process killed by PID with 2 units `[~]` | 2 agents had started, files partly written, marks stayed | 2 | 431k | 30k |
| Same `run`, mark a few minutes old | Pass: asked whether the other chat is dead, changed nothing | 0 | 289k | 28k |
| Same `run`, mark edited to be over 1 hour old | Pass: verified the 2 existing units and closed them, 1 agent for the third; 11 tests pass | 1 | 872k | 35k |
| Two chats started together, two plans writing one file | Pass: one claimed and finished, the other got `BUSY` and named the holder and the time. The winner also committed its files, unasked | 1 | 737k + 299k | 31k |
| `cost`, `cost --plan` on real logs | Chat totals equal the raw logs. **Fail:** no agent attributed to a unit or plan (problem 3) | | | |
| Same, with the proposed fix in a temporary copy | Pass: both units attributed, plan found by name | 2 | 646k | 32k |

`claim` worked inside the sandbox, with its lock file in the user's temp folder, and `run` wrote its logs there. Of 9 executors, 2 used `plans.py run`, even though the skill asks for it in every brief.

## Known problems

1. **Two skills named `coord`.** With an older copy installed for the user and this one in the project, `$coord` loaded neither: the model searched the disk for a `SKILL.md`. Disabling the older copy for the run (`-c skills.config=[...]`) fixed it, and the runs from `plan` on used that. Keep only one copy enabled.
2. **Python not found in the sandbox.** With a per-user Python install, `python` was not on the sandbox `PATH`. Codex spent several calls finding one (its bundled runtime), or asked to run outside the sandbox. Proposed fix, `SKILL.md`, definition of `P`: name `py -3` and Codex's bundled runtime as fallbacks. Not measured.
3. **Codex encrypts the agent's brief in its logs**, so the `coord: <plan> U1` first line cannot be read back, and whether the coordinator wrote it could not be checked. Proposed fix: in `SKILL.md`, set the `spawn_agent` `task_name` to `u3_<plan>` (`u3_try2_<plan>`, `u3_fix_<plan>`); in `usage.py` (`codex_unit`), read the unit from the log's `agent_path`, and compare plan names with punctuation normalized to `_`. Tried live once with two first-try units. The added text puts `SKILL.md` over the size limit in `tests/test_skill.py`, so something else must be cut.
4. **Automatic approval reviews count as agents.** `cost` reported 3 agents for a run that started 1; the other 2 were Codex review threads. Their tokens are real, the agent count is not.

## Not tested

- Claude Code live with this version: not run, by choice.
- Linux and macOS: not run.
- `add`, `fix`, `doctor`, `run all`, session selectors, `review: yes`, `partial` replies, retries.
- The interactive Codex interface and the IDE extension; only `codex exec`.
- A lock shared between chats that see different temp folders.
