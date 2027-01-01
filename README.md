<div align="center">

# 🧭 coord

**Plan big work in a file. Run it with one fresh agent per unit. Stop when you need to look.**

A skill for [Claude Code](https://code.claude.com/docs) and [Codex](https://learn.chatgpt.com/docs/build-skills).

[![tests](https://github.com/rickiezera/coord/actions/workflows/tests.yml/badge.svg)](https://github.com/rickiezera/coord/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/rickiezera/coord)](https://github.com/rickiezera/coord/releases)
[![license](https://img.shields.io/github/license/rickiezera/coord)](LICENSE)

[Install](#-install) · [Update](#-update) · [Quick start](#-quick-start) · [Commands](#-commands) · [How it works](#-how-it-works) · [FAQ](#-faq)

</div>

---

Long AI coding chats use a lot of tokens: every call reads the whole conversation again. Starting lots of agents can be just as wasteful, because each one has to rediscover your project.

`coord` splits the work into **units** and writes them to a Markdown plan. Each unit goes to one new agent with a short, precise brief. The main chat only manages the plan and checks the results.

- 🔁 **Resume anywhere.** Out of quota, crashed or closed the chat? Run the same command again.
- ✋ **You stay in charge.** Work is grouped into sessions, and each one ends where you test or decide.
- ⚡ **Parallel when it pays.** Independent units can run at the same time, and the chat tells you which.
- ✅ **Checked, not assumed.** Every unit has its own check, run before the unit is closed.

## 📦 Install

You need Git and Python 3.9 or newer. There are no other dependencies.

```sh
git clone https://github.com/rickiezera/coord.git
python coord/install.py
```

On macOS and Linux, use `python3` if `python` is not found. This installs the skill for your user, so it works in all your projects:

| Tool | Installed in | Only this one |
|---|---|---|
| Claude Code | `~/.claude/skills/coord` | `python coord/install.py claude` |
| Codex | `~/.agents/skills/coord` | `python coord/install.py codex` |

Open a new chat and type `/coord help` in Claude Code, or `$coord help` in Codex.

<details>
<summary><b>Install with npx instead</b></summary>

With Node.js, the [skills](https://github.com/vercel-labs/skills) CLI can install it too:

```sh
npx skills add rickiezera/coord -g -a claude-code -a codex
```

Python is still needed to run the skill.
</details>

## 🔄 Update

From an earlier version:

```sh
git -C coord pull
python coord/install.py              # update
python coord/install.py --uninstall  # or remove it
```

Installed with `npx`? Update it the way you installed it. Then open a new chat. Your old plans keep working, unchanged.

**Keep only one copy.** With two skills named `coord`, one for your user and one in the project, Codex loaded neither with `$coord`. The installer never deletes: a different copy it replaces goes to `skill-backups`, next to the `skills` folder. It does not look inside your projects.

## 🚀 Quick start

> In Codex, type `$coord` wherever you see `/coord`.

**1. Plan.** Describe what you want. Nothing is built yet.

```
/coord plan add a checkout with card payment and an email receipt
```

**2. Run.** This does the first session, then stops for you to try it.

```
/coord run checkout
```

**3. Keep going**, or send back what you didn't like.

```
/coord fix checkout u2 the total ignores the discount
/coord run checkout s2
```

## 🎛 Commands

| Command | What it does |
|---|---|
| `/coord plan <request>` | Writes the plan, names the file and tells you how to run it |
| `/coord run <plan>` | Runs the first pending session, then stops |
| `/coord run <plan> u1` | Runs only unit 1 (`u2-u4` runs a range) |
| `/coord run <plan> s1` | Runs the whole of session 1 |
| `/coord run <plan> all` | Goes session by session, still stopping at each approval |
| `/coord list` | Shows the plans with pending work |
| `/coord list <plan>` | Shows one plan item by item, with what is done |
| `/coord ready <plan>` | Shows what can start now, and why the rest has to wait |
| `/coord doctor <plan>` | Shows what is inconsistent in the plan, and how to fix it |
| `/coord add <plan> <request>` | Fits a new idea into the plan, without running it |
| `/coord fix <plan> u3 <what is wrong>` | Reopens and fixes only that unit |
| `/coord cost` | Shows the tokens this chat used, agents included |
| `/coord help` | Lists the commands |

`<plan>` can be just part of the file name. Leave it out to use the plan from this chat, or the only pending one in the folder.

## 🔍 How it works

```mermaid
flowchart LR
    A["/coord plan"] --> B[("plans/checkout.md")]
    B --> C["/coord run"]
    C --> D["Fresh agent<br/>for one unit"]
    D --> E{"Check<br/>passes?"}
    E -- no --> D
    E -- yes --> F["Close the unit<br/>in the plan"]
    F -- more units --> D
    F -- session done --> G(["✋ You test<br/>and decide"])
    G --> C
```

The plan is a normal Markdown file in your project, so you can read it, edit it and commit it. An existing TODO with checkboxes works too, and keeps its format.

```markdown
# checkout
Goal: customers pay by card and get a receipt | Folder: ~/shop | Read first: docs/api.md | Out of scope: refunds
## S1: Payment
- [x] U1 Create the order table | files: db/ | after: none | check: `pytest tests/db`
  - evidence: pass | exit 0 | rev 1a2b3c4+changes | files 9f8e7d6c5b4a | 2027-01-01 14:05:00 | pytest tests/db
- [x] U2 Charge the card | files: pay/ | after: U1 | check: `pytest tests/pay` | review: yes
**Stop: make a test purchase** (approved 2027-01-01)
## S2: Email
- [~] U3 Send the receipt | files: mail/ | after: U2 | check: `pytest tests/mail`
- [ ] U4 Show the receipt in the account page | files: web/ | after: U3 | check: the receipt opens from the order list
**Stop: read the email you received**
```

`[ ]` to do · `[~]` started, not closed · `[x]` done · `[!]` blocked

`(approved YYYY-MM-DD)` records that you passed a Stop. `review: yes` is optional: one more fresh agent reviews that unit.

**What the script checks by itself**

- **Reservation.** A unit is checked and marked `[~]` in one step, against every copy of every plan in the repository, worktrees included, and against uncommitted changes.
- **Plan validation.** Repeated IDs, cycles, missing dependencies and invalid states are errors. The rest are warnings.
- **Test evidence.** A `check` written as a command is run and recorded under the unit. If the unit's files change later, the record is stale. Only those files are watched, not what they depend on.
- **Searchable logs.** Long output goes to a file. The chat gets the exit code, the errors and the last lines, and can search the rest.

**Where savings are expected to come from**

- A new agent per unit does not carry the history of the units before it.
- Small units keep each agent's context short. One that grows too big stops at a clean point, and a fresh one continues.
- Briefs point to files and symbols, replies are short, and long output stays out of the context.
- Well-specified work can go to a lighter model, where your tool allows it.

Coordinating uses tokens too, so a small task may not be worth it. Measure it on your own projects with `/coord cost`.

These are expectations, not results. In a [small benchmark on Codex](docs/benchmark.md), coord used several times the tokens of one plain chat per approved feature, on tasks the chat finished without growing large, and v1.2.0 was not measurably better than v1.1.0; long chats were not tested.

## 🔒 Privacy

- Commands run through the script (`plans.py run`, which agents are asked to use for long commands) are kept **with their output** in a `coord` folder inside the system temp folder. coord does not delete them. Do not put secrets in commands.
- Evidence lines are written in the plan, command included, with obvious secrets masked. Masking can miss some, so read the plan before you share it.
- `cost` reads session logs already on your computer. The script sends nothing anywhere.

## ❓ FAQ

**Does it start on its own?**
No. It only runs when you type the command. It replies in your language.

**Will it commit my code?**
Only if you or your project's instructions ask for commits. `CLAUDE.md` and `AGENTS.md` take priority over the skill.

**What does `cost` read?**
The session logs of Claude Code and Codex. It reports tokens only: new input, cache write, cache read and output, as far as each log has them.

**Do I need RTK?**
No. It is optional, and used only if you or your project ask for it.

**Does it run several agents at once?**
When it saves time and is safe: the units don't depend on each other, write different files and don't compete for the same build, port or database. Up to 4 at once. To change that, say so in your request or in `CLAUDE.md`/`AGENTS.md`.

**Can I run two plans at the same time?**
Yes, in separate chats. Reserving a unit is atomic and sees every copy of the plans in the repository: if another unit in progress has its files, `coord` does another one or stops and tells you. The limits:

- It relies on the files listed in the plans.
- Chats that see different temp folders (some sandboxes) do not share the lock.
- Other repositories, and chats that don't use `coord`, are not seen, except through uncommitted changes in this repository.

For two big plans, a Git worktree for each is still the safest choice.

**How well tested is it?**

- The scripts have automated tests. For v1.2.0 they passed on Linux and Windows, with Python 3.9 and 3.13. On macOS they had not run at release time: GitHub had no machine available.
- Codex: tried live on Windows with `codex exec`. Results, known problems and what was not tried are in the [integration notes](docs/integration.md).
- Claude Code: earlier versions were used there. The skill text of v1.2.0 has not been tried live there.

If something looks off, please [open an issue](https://github.com/rickiezera/coord/issues).

## 🤝 Contributing

Issues and pull requests are welcome. The skill's instructions are in [`SKILL.md`](skills/coord/SKILL.md) and its helper script is [`plans.py`](skills/coord/plans.py). Run the tests with:

```sh
python -m unittest discover tests
```

## 🙏 Credits

Some ideas were inspired by Planning with Files, Superpowers, RTK, Context Mode and Caveman.

## 📄 License

[MIT](LICENSE)
