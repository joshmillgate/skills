# Skills

Skills I use with [Claude Code](https://claude.com/claude-code), shared for anyone to use.

| Skill | What it does |
|---|---|
| [`cloud`](skills/cloud) | Run a task in Claude Code's cloud from a chat with no terminal, such as a [Conductor](https://conductor.build) chat, then bring the finished branch back |

## Install

```
npx skills add joshmillgate/skills --skill cloud
```

Or copy `skills/cloud` into `~/.claude/skills/`.

## cloud

`claude --cloud` refuses to start without an interactive terminal, and a Conductor chat doesn't
have one. This skill gives it one, so you can type:

```
/cloud fix the flaky date tests and push the branch
```

Claude writes up the task, starts the cloud session, gives you the link, watches it, and merges
the finished branch into your workspace (fast-forward only) so you can review the diff.

**You need**

- macOS or Linux, Python 3 and git (tested on macOS with Claude Code 2.1.358)
- Claude Code signed in to a Claude account that has cloud sessions, with GitHub connected
- A repository hosted on GitHub

**Good to know**

- The cloud starts from what is on GitHub. If you have unpushed work, Claude commits and pushes
  your feature branch first.
- Your `.env` files, local databases, MCP servers and `~/.claude` folder are not in the cloud.
- Your global `~/.claude/CLAUDE.md` is not sent unless you ask for it (`--global-rules`), because it
  can hold private notes.
- Each session uses your own Claude plan.
- Started sessions are listed in `~/.claude/cloud-sessions.jsonl` on your computer.
- It relies on how the Claude Code command line behaves today, so an update could break it.

Not affiliated with Anthropic or Conductor.

## Licence

[MIT](LICENSE)
