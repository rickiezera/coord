<div align="center">

# 🧭 coord

**Plan big work in a file. Run it with one fresh agent per unit. Stop when you need to look.**

A skill for [Claude Code](https://code.claude.com/docs) and [Codex](https://learn.chatgpt.com/docs/build-skills).

[![tests](https://github.com/rickiezera/coord/actions/workflows/tests.yml/badge.svg)](https://github.com/rickiezera/coord/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/rickiezera/coord)](https://github.com/rickiezera/coord/releases)
[![license](https://img.shields.io/github/license/rickiezera/coord)](LICENSE)

[Install](#-install) · [Quick start](#-quick-start) · [Commands](#-commands) · [How it works](#-how-it-works) · [FAQ](#-faq)

</div>

---

Long AI coding chats get expensive: every call reads the whole conversation again. Starting lots of agents can be just as wasteful, because each one has to rediscover your project.

`coord` splits the work into **units** and writes them to a Markdown plan. Each unit goes to one new agent with a short, precise brief. The main chat only manages the plan and checks the results.

- 💸 **Fewer tokens wasted.** Agents start without your chat history, and are told where to look.
- 🔁 **Resume anywhere.** Out of quota, crashed or closed the chat? Run the same command again.
- ✋ **You stay in charge.** Work is grouped into sessions, and each one ends where you test or decide.
- ⚡ **Parallel when it pays.** The skill decides by itself when independent units can run at the same time, and tells you.
- 🚦 **Two chats, no collisions.** Before each unit, it looks for other plans in progress that touch the same files.
- ✅ **Checked, not assumed.** Every unit has its own check, and the main chat runs it before closing the unit.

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

<details>
<summary><b>Update or uninstall</b></summary>

```sh
git -C coord pull
python coord/install.py              # update
python coord/install.py --uninstall  # remove
```

The installer never deletes anything. If it finds a different copy, it moves it to `skill-backups`, next to the `skills` folder.
</details>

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
| `/coord add <plan> <request>` | Fits a new idea into the plan, without running it |
| `/coord fix <plan> u3 <what is wrong>` | Reopens and fixes only that unit |
| `/coord cost` | Shows what this chat used, agents included |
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

The plan is a normal Markdown file in your project, so you can read it, edit it and commit it:

```markdown
# checkout
Goal: customers pay by card and get a receipt | Folder: ~/shop | Read first: docs/api.md | Out of scope: refunds
## S1: Payment
- [x] U1 Create the order table | files: db/ | after: none | check: pytest tests/db
- [~] U2 Charge the card | files: pay/ | after: U1 | check: pytest tests/pay
**Stop: make a test purchase**
## S2: Email
- [ ] U3 Send the receipt | files: mail/ | after: U2 | check: pytest tests/mail
```

`[ ]` to do · `[~]` started, not closed · `[x]` done · `[!]` blocked

**Where the savings come from**

- **One unit, one new agent.** Old context is not carried from one unit to the next.
- **Agents only when they help.** Tiny units are done directly, with no agent.
- **Briefs that point.** Agents get files, symbols and limits, and reply in 15 lines or fewer.
- **The right model for the job.** Simple searches and well-specified units can use a cheaper model, where your tool allows it.
- **Quiet commands.** Long output is saved to a temporary file. The chat sees the exit code, the errors and the last lines.

How much you save depends on the work. Use `/coord cost` to measure it on your own projects.

## ❓ FAQ

**Does it start on its own?**
No. It only runs when you type the command.

**Will it commit my code?**
Only if you or your project's rules allow commits. `CLAUDE.md` and `AGENTS.md` take priority over the skill.

**I already have a TODO file. Can I use it?**
Yes. Existing Markdown plans with checkboxes work, and keep their format.

**What does `cost` read?**
Session logs already on your computer. The script sends nothing anywhere. In Claude Code you get an estimate at API list prices, which is not what a subscription charges you. In Codex you get token counts, without a price.

**Does it run several agents at once?**
When it saves time and is safe: the units don't depend on each other, write different files and don't compete for the same build, port or database. Up to 4 at once; otherwise, one at a time. To change that, say so in your request or in `CLAUDE.md`/`AGENTS.md`.

**Can I run two plans at the same time?**
Yes, in separate chats. Before starting a unit, `coord` compares its files with the units in progress in every plan of the repository, worktrees included, and with your uncommitted changes. If something is taken, it does another unit or stops and tells you. It relies on the files listed in the plans, and it does not see other repositories or chats that don't use `coord`, except through the uncommitted changes they leave. For two big plans, a Git worktree for each is still the safest choice.

**Which languages does it speak?**
It replies in yours.

**How well tested is it?**
The scripts have automated tests on Windows, macOS and Linux. In Claude Code, `plan` and `run` were also tried in real chats. In Codex, only loading the skill was confirmed for 1.0, not a full run. If something looks off, please [open an issue](https://github.com/rickiezera/coord/issues).

## 🤝 Contributing

Issues and pull requests are welcome. The skill's instructions are in [`SKILL.md`](skills/coord/SKILL.md) and its helper script is [`plans.py`](skills/coord/plans.py). Run the tests with:

```sh
python -m unittest discover tests
```

## 📄 License

[MIT](LICENSE)
