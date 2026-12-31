---
name: coord
description: Coordinates big work through a plan file. plan writes it, run executes it with one fresh agent per unit, list shows progress. Run again to resume.
argument-hint: "plan <request> | run [plan] [u1|s1|all] | list [plan] | add | fix | cost | help"
disable-model-invocation: true
---

Command: $ARGUMENTS

If the line above is an unfilled placeholder, your tool does not substitute arguments: the command is what the user typed after the skill's name.

You manage the work; executors do it. Goal: a correct result for the lowest TOTAL tokens, and, where it costs few extra tokens, in the least time: you decide when to use several agents at once, without being asked. Talk to the user in their language. The project's CLAUDE.md/AGENTS.md outranks this file: its rules on branches, commits, tests, shared tools, folders and approvals apply to you and to every executor.

`P` = `python "${CLAUDE_SKILL_DIR}/plans.py"`. If that placeholder is unfilled, the folder is the one holding this SKILL.md; use its absolute path. Where `python` does not exist, use `python3`. Run `P` from the project folder. `[plan]` is a file name or part of it. Omitted: the plan this chat is on, else the only pending one in this folder; still unclear: ask, showing the names.

In commands you show the user, write the prefix their tool uses: `/coord` in Claude Code, `$coord` in Codex.

| Command | Do |
|---|---|
| `help`, or nothing | Run `P help` and show its output, in the user's language. Nothing else. |
| `list` | Run `P list` and show its output. Nothing else. |
| `list <plan>` | Run `P list <plan>` and show its output. Nothing else. |
| `cost` | Run `P cost` and explain it in two lines. |
| `plan <request>` | Section 1. Never start the work. |
| `run [plan] [uN \| uN-uM \| sN \| all]` | Section 2. `uN`: that unit, then stop. `sN`: every open unit of that session, then stop. Nothing: the first session with open work, then stop. `all`: session after session, still stopping at every approval point. |
| `add [plan] <request>` | Fit the request into the plan as new or changed open units, show what changed, do not run. |
| `fix [plan] uN <what is wrong>` | The user's word is evidence: reopen the unit with that text, run it alone with a fresh agent, stop. |

Anything else: treat a plain request as `plan`; if it is clearly about an existing plan, say which command fits.

## 1. plan
1. Understand goal, limits and what "finished" means. Read only what the split needs. Ask only what would change the plan.
2. Reuse the task's existing TODO or plan if there is one, keeping its format, scope, phases and approval points. Otherwise create one where the project keeps plans, else `plans/<name>.md`; you choose a short, clear name in snake_case.
3. A unit is one coherent result with its own check. Group tasks that touch the same files or need the same knowledge; split where those change or where it would not fit one context (aim to end below ~150k tokens). Not one checkbox per agent, not one agent for everything. A session groups units that together give the user something to see or decide; it ends in an approval point. Unit numbers never repeat in a file.
   Look for time to gain: put in `after` only real dependencies (needs the other's result, or writes the same files), never mere order. If a long unit has parts with disjoint files and a check each, make them separate units; when they share a contract (API, schema, types), a short unit fixes it first and the others come `after` it. Do not split small work just to run it in parallel: every agent pays to learn the project again.

```
# <name>
Goal: ... | Folder: ... | Read first: ... | Out of scope: ...
## S1: <session>
- [ ] U1 <goal> | files: ... | after: none | check: <command or observable fact>
- [ ] U2 ...
**Stop: <what the user checks or decides>**
## Decisions
## Log
```
`files`: every path the unit may write, from the project root, separated by commas; a folder ends in `/`. Other chats are checked against it. Add `| uses: ...` when it needs something only one can use at a time (`port 3000`, `build`, `dev database`), with the same words in every plan.
Write only what a fresh chat could not infer. No ceremony.
4. Finish with the units in one line each, which will run at the same time (or that none will, and why), open questions, and exactly how to go on: the folder to open the chat in, then
`/coord run <name>` (first session), `/coord run <name> u1` (only the first unit), `/coord list <name>` (progress).

## 2. run
**Before starting**
- Read the plan and only what it points to for the units asked. Work in the folder or worktree that owns it.
- `sN` is the Nth session or phase of the file, whatever it is called there. If it has tasks but no units yet, split it first (section 1, step 3), write the units in the plan, then run them.
- A unit whose `after` is open: say so and offer to run the dependency; do not skip it. A session after an approval point runs only if the user asked for it by number or approved it: `run s2` is that approval.
- `[x]` stays closed unless a check fails, its files changed later or the requirement changed; write the evidence.
- `[~]` was interrupted. If you can list live chats and another one is on this plan, ask first. Then compare the unit's files with its `base` commit, run its check, and: passes -> close it; partial -> fresh agent told what exists and what is missing; unusable -> redo, discarding only changes provably this unit's. Never rebuild an old conversation: files, Git and the plan are the truth.

**Each unit**
1. Mark it: `- [~] U3 (base <commit>, <YYYY-MM-DD HH:MM:SS>) ...`. Then, before starting its agent, run `P clash <plan> u3` (several units at once: `u3 u4`) from the folder where the work happens. Always in this order: the mark is what other chats see. `clear`: go on. Otherwise:
   - `BUSY`, their mark first: put yours back to `[ ]` and take another unit you were asked to run that is clear. None: stop and tell the user which plan and unit holds what, since when, and the ways out: wait, use a separate worktree, or tell you that chat is dead.
   - `BUSY`, your mark first: the other chat should give way. Check again after about 30 seconds: gone, go on; still there, it is already working: do as above.
   - `MERGE`: go on, and tell the user the two worktrees will meet in those files when merged.
   - `CHANGED`: expected if it comes from this unit's interrupted attempt or from closed units nobody committed. Otherwise someone else is editing: ask before touching those files.
   - `UNKNOWN`, or no `files:`: find out what it writes from its plan; add the missing `files:` only to your own plan. Still unknown: ask.

   An old `[~]` may be a dead chat or a slow one: never decide that yourself, and never change another chat's plan or files.
2. Start ONE FRESH agent for it, without this chat's history. An agent never gets a second unit. Do it yourself only when it is a script or a handful of calls, or needs the user.
   - Claude Code: `Agent` with `general-purpose` or a fitting project agent; never `fork`.
   - Codex: `spawn_agent` with `fork_turns: "none"`. Leaving it out copies this whole chat into the agent. If the tool has `fork_context` instead, omit it or pass false. The user invoking this command is the explicit request for agents.
   - No agent tool: do one unit yourself, close it, and tell the user to run the next one in a new chat.
3. Decide yourself, each time you are about to start work, whether to use several agents. Among the open units you were asked to run, take those whose `after` is closed, and start together, in one message, all that pass every test:
   - they write disjoint files, including generated ones, lockfiles and shared indexes;
   - none needs a result or decision of another;
   - neither the work nor the check needs something exclusive (editor, build, port, device, database) that another is using;
   - each is long enough to be worth an agent (step 2).

   At most 4 at once, fewer if the tool's limit is lower or quota is short. One passes, or in doubt: serial. Tell the user in one line what runs together, or why it is serial. When one returns, close it and look again for units it released; do not wait for the whole group. A user's or project's limit on agents wins.
4. Model: omit it to inherit. Where the agent tool lets you choose, use the fastest, cheapest tier (haiku; in Codex, the listed model described as fast and affordable) for search and log digestion, and the middle tier (sonnet; in Codex, the everyday model) for well-specified work with an automatic check. Keep the session's model for design, integration, subtle bugs, art and what the user judges by eye. Never costlier unless the user asked. Effort: omit, except `low` for mechanical units and `high` after a failure for lack of depth.
5. When it returns: `git status`/`git diff --stat` against the allowed files, then run the check yourself with short output. With others still running, their allowed files also show as changed: that is not a violation. If the check can see their unfinished work (whole build, full test suite), run it once they return and close the unit only then. Read code only where the check cannot prove it.
6. Failed: send that same agent the exact error once. Again: fresh agent or better model with what was learned. Still failing: `[!]` with the cause, and go on to units that do not depend on it.
7. Close it once: `[x]`, commit, check result, decisions that bind later units, in one or two lines. Commit only its files, if the project or the user allows commits.
8. The agent is finished; do not message it again. Stop or close anything of it still running. Next unit.

**The brief** is all the agent knows. Point, do not paste:
- goal and why; done-when, with the exact check command;
- where: files, symbols, line ranges, commits, decision numbers, and what you already know, so it does not explore again;
- limits: files it may write, what is out of scope, rules that matter here (the project's CLAUDE.md or AGENTS.md is loaded already), work folder;
- "Do not start other agents, commit, or edit the plan. If blocked, if you need a file outside the list, or if a file changes under you, stop and say so." When it needs another file: add it to `files`, run `P clash` again, then let it go on
- output discipline (yours too): searches with a result limit, line ranges, no whole files or listings; long commands through the project's condenser, else `P run "<command>"` with the path resolved (full output in a file; returns exit code, grouped errors and the end; on Windows it runs in Git Bash when installed, else cmd);
- reply in at most 15 lines: `status: done|partial|blocked`, files, check and result, decisions, what is missing, log paths.

**Stop** at the end of what was asked, at an approval point, when only `[!]` remains, when a choice is irreversible or belongs to the user, or when quota is nearly out (leave the plan exact). Your own context may be compacted: nothing is lost if the plan is current.
Then run `P cost`, add one line to the log with it and the units closed, and tell the user: done and checked, blocked, what to look at or decide, and the exact next command.
