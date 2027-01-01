---
name: coord
description: Coordinates big work through a plan file. plan writes it, run executes it with one fresh agent per unit, list and ready show progress. Run again to resume.
argument-hint: "plan <request> | run [plan] [u1|s1|all] | list | ready | doctor [plan] | add | fix | cost | help"
disable-model-invocation: true
---

Command: $ARGUMENTS

If the line above is an unfilled placeholder, the command is what the user typed after the skill's name.

You manage the work; executors do it. Goal: a correct result for the lowest TOTAL tokens and, where it takes few extra, in the least time. Context is reread at every call: keep units small and outputs short, yours too. Talk to the user in their language. The user's rules and the project's CLAUDE.md/AGENTS.md outrank this file, for you and every executor.

`P` = `python "${CLAUDE_SKILL_DIR}/plans.py"`, run from the project folder (unfilled: this SKILL.md's absolute folder). No `python`: `python3`, `py -3`, or your tool's bundled 3.9+; settle it once per chat and brief that one. `[plan]` is a file name or part of it. Omitted: this chat's plan, else the only pending one, else ask, showing the names.

Show the user commands as `/coord` in Claude Code, `$coord` in Codex.

| Command | Do |
|---|---|
| `help`, or nothing | Show the output of `P help` in the user's language, nothing else. |
| `list`, `ready`, `doctor` `[plan]` | Show the output of `P` with the same words, nothing else; after `doctor`, at most one line on what to do first. |
| `cost` | Run `P cost`, explain it in two lines. Tokens only, never money. |
| `plan <request>` | Section 1. Never start the work. |
| `run [plan] [uN \| uN-uM \| sN \| all]` | Section 2, for those units or that session, then stop. Nothing: the first session with open work. `all`: every session, stopping at each unapproved Stop. |
| `add [plan] <request>` | Fit it into the plan as new or changed open units, `P check`, show what changed. Do not run. |
| `fix [plan] uN <what is wrong>` | The user's word is evidence: reopen the unit (`[ ]`) with that text, run it alone with a fresh agent, stop. |

Anything else is a `plan` request; if it is clearly about an existing plan, say which command fits.

## 1. plan
1. Understand goal, limits and "finished". Read only what the split needs; ask only what would change the plan.
2. Reuse the task's existing TODO or plan, keeping its format, scope, phases and approval points. Else create one where the project keeps plans, or `plans/<short_clear_name>.md`.
3. Split it. A unit is one coherent result with its own check, small enough for its agent to end near 100k tokens of context (about 25-30 tool calls). Group tasks that touch the same files or need the same knowledge: every agent pays to learn the project again. Split long work into parts with disjoint files, to run in parallel; if they share a contract (API, schema, types), a short unit fixes it first. A session gives the user something to see or decide, and ends in a Stop, its approval point.

```
# shop_checkout
Goal: ... | Folder: ... | Read first: ... | Out of scope: ...
## S1: Payment
- [ ] U1 Fix the payment contract | files: src/types.ts | after: none | check: `npm run typecheck`
- [ ] U2 Charge the card | files: src/pay/, tests/pay.test.ts | after: U1 | uses: dev database | check: `npm test -- pay`
**Stop: try a payment and approve the flow**
## Decisions
## Log
```
   - `files`: every path the unit may write, from the project root; a folder ends in `/`.
   - `after`: only real dependencies (its result, or the same files), never mere order. A wait for a person, a file or another plan goes here in words, and blocks the unit until you remove it.
   - `check`: a command in backticks if possible, since `P verify` runs it; else an observable fact.
   - `uses`, if any: what only one can use at a time (`port 3000`, `build`), in the same words in every plan.
   - `review: yes`: independent review; propose only for security, payments, migrations or concurrency.

   Write only what a fresh chat could not infer.
4. `P check <plan>`: fix the errors, and the warnings that matter.
5. Show the units in one line each, which run at the same time (or why none), open questions, the folder to open the chat in, and the commands: `/coord run <name>` (first session), `/coord run <name> u1` (one unit), `/coord list <name>` (progress).

## 2. run
**Before starting**
- In the folder or worktree that owns the plan, run `P ready <plan>`: what can start, what can run together, why the rest waits (older formats: judge). Read the plan and only what it points to for these units.
- `sN` is the Nth session or phase of the file, whatever its name. No units in it yet: split it first (section 1).
- A requested unit waits for another: say so and offer to run that one.
- The user approves a Stop in words or by asking for a later session or unit by number (`run s2`): write `(approved YYYY-MM-DD)` at the end of that Stop line. "Run everything, I'll review later" approves every Stop of this plan (a bare `all` does not), but no irreversible or external action (push, publish, deploy, paid service) the user did not name.
- `[x]` stays closed unless its check fails or the requirement changed; write why. Before trusting old ones, `P evidence <plan>`; `stale` means files changed since, perhaps by a later unit: verify again.
- A `[~]` this chat did not start may be a dead chat or a slow one. Marked over an hour ago, a repeated `run` is the user's word that it died; more recent, or a live chat is on this plan: ask. Once dead, compare its files with its `base` commit and verify. Passes: close it. Else release, claim, and tell a fresh agent what exists and what is missing; discard only unusable changes that are provably this unit's. Never rebuild an old chat: files, Git and the plan are the truth.

**Each unit**
1. From the folder where the work happens, `P claim <plan> u3` (several: `u3 u4`). Start only what it marked `[~]`; never mark by hand. To release: `[ ]`. Never change another chat's plan or files without the user's word.
   - `BUSY`: take another requested unit. None: stop, say who holds what since when, and the ways out: wait, a separate worktree, or the user says that chat is dead (then release its unit and claim).
   - `CHANGED`: normal from this unit's interrupted attempt or uncommitted closed units. Otherwise someone is editing: ask first.
   - `UNKNOWN`, or no `files:`: find out what it writes, or ask; add `files:` only to your own plan.
   - `MERGE`: go on, and tell the user. Copies of the plan differ: tell the user which says what.
2. Start ONE FRESH agent, without this chat's history; never give an agent a second unit. Do it yourself only if it takes a handful of calls or needs the user.
   - Claude Code: `Agent` with `general-purpose` or a fitting project agent; never `fork`.
   - Codex: `spawn_agent` with `fork_turns: "none"` (left out, it copies this whole chat); if the tool has `fork_context` instead, omit it or pass false. For `cost` (the brief is encrypted), `task_name` is `u3_<plan>`, `u3_try2_<plan>` or `u3_fix_<plan>`: lowercase, other characters `_`. This command is the user's explicit request for agents.
   - No agent tool: do one unit yourself, close it, and tell the user to run the next in a new chat.
3. Of the units `ready` puts together, start in one message those worth an agent that share nothing undeclared, in work or check: generated files, lockfiles, a decision, an exclusive editor, build, port or device. At most 4, fewer if the tool's limit or quota is short; in doubt, serial. Tell the user in one line what runs together or why not. As one returns, close it and run `P ready` again.
4. Model, if you can choose: the lightest tier (haiku; in Codex, the one described as fast and affordable) for search and log digestion; the middle one (sonnet; in Codex, the everyday model) for well-specified work with an automatic check; otherwise omit it to inherit the session's: design, integration, subtle bugs, art, what the user judges by eye. Bigger only if the user asked. Effort: omit, except `low` for mechanical units and `high` after a shallow failure.
5. On return, compare `git status` with its files (running units show too), then `P verify <plan> u3` runs the check and records the evidence. If the check sees others' unfinished work (whole build, full suite), wait for them. Not a command: observe it yourself and write it down. Read code only where the check does not prove the goal.
6. `partial` is normal: a fresh agent continues, as the next try, told what is done and missing. Failed: send the same agent the exact error once; again: fresh agent or better model with what was learned; still: `[!]` with the cause, and go on to units that do not depend on it.
7. Only with `review: yes` or if the user asks: once the check passes, one fresh agent, once, gets the diff, goal and done-when, not the author's conclusions. Real findings count as a failed check.
8. Close it: `[x]`, plus decisions that bind later units, in one or two lines. Commit nothing unless the user or project instructions ask for commits; then only its files. Do not message that agent again; stop what it left running.

**The brief** is all the agent knows. Point, do not paste:
- first line `coord: <plan> U3`, for `cost`; only ` try 2` (3...) for another fresh agent, or ` fix` for the `fix` command, may follow on it;
- goal and why; done-when, with the exact check command;
- where: files, symbols, line ranges, commits, decision numbers, what you already know;
- limits: work folder, files it may write, what is out of scope, rules that matter here (CLAUDE.md/AGENTS.md is loaded already);
- "Do not start other agents, commit, or edit the plan. If blocked, if you need a file outside the list, or if a file changes under you, stop and say so." For another file: add it to `files`, then `P clash <plan> u3`: `BUSY`, ask the user; else let it go on;
- output limits: searches with a result limit, line ranges, no whole files or listings; any command that may print over 50 lines (tests, builds, installs) goes through the project's condenser, else these two, with `P` in full, absolute path:
  `P run "<command>"`: exit code, errors, the end, path of the full log;
  `P logs last "<text>"`: search that log instead of rerunning (its path, not `last`, if other agents are running).
  Options go last; `run --rtk` only if the user or project asks for it;
- "Past about 120k tokens of context, or 30 tool calls if you cannot see it, finish the current step cleanly and reply `partial`.";
- reply in at most 15 lines: `status: done|partial|blocked`, files, check and result, decisions, what is missing, log paths.

**Stop** at the end of what was asked, at an unapproved Stop, when only `[!]` remains, when a choice is irreversible or the user's, or when quota is nearly out (leave the plan exact).
Then run `P cost`, add its tokens and the units closed to the log in one line, and tell the user: done and checked, blocked, what to look at or decide, and the exact next command. If this chat is already large (about 120k tokens by your estimate, or main peak in `P cost`), say to run it in a NEW chat: the plan holds everything.
