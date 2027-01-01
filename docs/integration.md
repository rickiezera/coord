# Live integration test: Codex

- **Date:** 2027-01-01
- **Skill:** branch `coord-v2`, commit 2a2d8ae; the fixes below were run from the working tree after 652aec3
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

## Defects found and fixed

The table above is the run before the fixes. The fixes were then proved with a second small project (3 units, Codex's approvals and sandbox as before, older user copy of the skill disabled for the run only):

| Scenario (command) | Result | Agents | Tokens (chat total) |
|---|---|---|---|
| `$coord run mini-tools all` | Pass: 3 units closed, 9 tests pass, no commit made | 3 | 878k |
| `$coord fix mini-tools u1 <problem>` | Pass: new agent, regression tests added, no commit | 1 | 531k |
| `cost --plan mini-tools` | Pass: U1, U2, U3 each attributed to the plan; U1 shows `1+fix` and the fix counts as rework; none unattributed | 4 | 1,409k (both chats) |

1. **Codex encrypts the agent's brief**, so the `coord:` line cannot be read back. Fixed: `SKILL.md` names the `spawn_agent` `task_name` (`u3_<plan>`, `u3_try2_<plan>`, `u3_fix_<plan>`), `cost` reads it from `agent_path`, and compares plan names with punctuation normalized to `_`. A readable `coord:` line still counts. Live: `u1_mini_tools` to `u3_mini_tools` and `u1_fix_mini_tools` for the plan `mini-tools`. `try2` is covered by synthetic logs only. Agents named any other way stay unattributed.
2. **Python not found in the sandbox.** `SKILL.md` now names the fallbacks (`python3`, `py -3`, the tool's bundled Python) and asks to settle it once per chat. Live: the coordinator used Codex's bundled Python 3.12. Calls saved were not measured.
3. **Automatic approval reviews counted as agents.** Threads marked `guardian_review` are no longer agents; their tokens are counted with the coordinator, and `cost` says so. Checked on the logs of the first run: totals unchanged, agent counts down from 3 to 1 in one chat and from 1 to 0 in another. The second run triggered no review.
4. **Unasked commit.** `SKILL.md` now says to commit nothing unless the user or the project's instructions ask. Live: no commit in either run.

## Open

- **Two skills named `coord`.** With an older copy installed for the user and this one in the project, `$coord` loaded neither: the model searched the disk for a `SKILL.md`. Disabling the older copy for the run (`-c skills.config=[...]`) fixed it. Keep only one copy enabled.
- **`plans.py run` is rarely used** (2 of 9 executors in the first run, 0 of 4 in the second). `SKILL.md` now asks for it for any command that may print over 50 lines; every command in the second project was shorter than that, so the change is unproven. The brief is encrypted, so whether the coordinator pasted the line cannot be checked.

## Not tested

- Claude Code live with this version: not run, by choice.
- Linux and macOS: not run.
- `add`, `doctor`, session selectors, `review: yes`, `partial` replies, retries.
- The interactive Codex interface and the IDE extension; only `codex exec`.
- A lock shared between chats that see different temp folders.
