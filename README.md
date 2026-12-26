# AI Trio

Manage Git worktrees across repositories with [`aiws`](WORKSPACES.md), or open a planner, worker and reviewer in one [Herdr](https://herdr.dev/) tab. Each pane runs a separate interactive Codex CLI or Claude Code session. Give the task to **Planner** and follow the implementation and review as they happen.

```text
┌───────────────────────────┬─────────────────────────┐
│                           │ Worker                  │
│ Planner                   │ Implements in a worktree│
│ Clarifies scope, assigns  ├─────────────────────────┤
│ work and reports back     │ Reviewer                │
│                           │ Checks the diff & tests │
└───────────────────────────┴─────────────────────────┘
```

## Install

Use Python 3.11+, Git and [uv](https://docs.astral.sh/uv/). The workspace commands run on macOS and Linux without Herdr, model credentials or a hosted Git provider. Install from a checkout containing the workspace changes. The original v0.1.0 tag predates `aiws`.

```sh
# From this source checkout
uv tool install .
aiws --help
```

If the shell cannot find the command, run `uv tool update-shell` and open a new terminal. If you already have `aiws` or `ai-trio`, preserve them by using a dedicated virtual environment instead (see [Development](#development)). Activate it with `source .venv/bin/activate` in any shell where you want these commands.

## Manage workspaces

```sh
# In your project
aiws check
aiws new fix-login
aiws mon
aiws diff fix-login
```

Use `aiws new fix-login ./api ./web` for a multi-repo task. Each repo gets its own checkout. A trio started with the same name and engine from the original project reuses its worker checkout. [See all workspace commands](WORKSPACES.md), including protected cleanup, collection and fast-forward sync.

## Run interactive trios

Install [Herdr Desktop and core](https://herdr.dev/download/) and at least one signed-in agent CLI. Make sure `herdr-app`, `hc`, and `codex` or `claude` are on your shell's PATH.

```sh
ai-trio doctor                 # or ai-trio doctor --claude
ai-trio setup                  # optional menu and skills
```

**Compatibility** · The interactive path was tested on Apple Silicon macOS with Herdr Desktop 0.1.21, hc 0.1.23, Codex CLI 0.178.0 and Claude Code 2.1.351. Linux desktop support is experimental. Native Windows and remote Herdr machines are outside this release. AI Trio has no third-party Python runtime dependencies.

## Start a task

From any directory inside a Git checkout, choose one command.

```sh
ai-trio                       # default Codex trio
ai-trio fix-login             # named Codex trio
ai-trio fix-login --claude    # separate Claude Code trio
```

Or open a local Git project in Herdr and select **+ → AI Trio · Codex** or **AI Trio · Claude Code**. Each menu selection starts a fresh task in the current project. Click an existing tab to go back. If Herdr's menu cannot find the program, check that `ai-trio-launch` is on the login shell's PATH.

Complete any native trust, sign-in or onboarding prompts yourself. The launcher focuses Planner. Try a small first request.

> Find the cause of the failing login test. Ask Worker to make the smallest fix and Reviewer to reproduce the failure and verify the fix. Show me the diff and test output before committing.

The working agreement assigns implementation to Worker and independent verification to Reviewer. It instructs Planner to ask before Git publication or destructive actions. These are instructions for the agents. Each session uses its own model context and can incur provider usage charges.

## Return, inspect and repair

| Command | What happens |
| --- | --- |
| `ai-trio` or `ai-trio --herdr` | Return to the checkout's task named `default` |
| `ai-trio fix-login` | Reopen missing roles by session ID and restore the split and focus |
| `ai-trio fix-login --tabs` | Put the three roles in separate tabs. Rerun without the flag to rejoin |
| `ai-trio list` | Show saved tasks and open roles for this checkout |
| `ai-trio status fix-login` | Show role IDs, process status and the policy for new launches |
| `ai-trio repair fix-login` | Restore an existing task without creating a new task name |
| `ai-trio workspace fix-login` | Create or reuse the worker's Git worktree and print its path |

Add `--claude` to operate on the Claude Code version of a task. Choose names up to 48 characters starting with a letter or digit, using letters, digits, dashes and underscores. CLI command names are reserved.

A worker requests a worktree when it needs to edit files. It reuses a matching aiws checkout if one exists. Otherwise Git creates a detached worktree at the main checkout's current HEAD. Commit or otherwise preserve work there before removing the worktree. The launcher never automatically resets or removes it. In standard mode, Git operations or worktree access may require a native permission decision. You can also prepare the worktree from a regular shell with the command above.

## Reasoning effort

On launch and resume, the planner requests `xhigh` reasoning. The worker and reviewer request `high`. The same settings apply in Codex Plan mode. Use a model that supports both levels. Existing open or adopted sessions keep their current effort. Higher effort can increase latency and usage.

## Permissions

Standard launches use Codex `workspace-write` with approval `on-request` or Claude Code's `default` mode. Check the actual mode in the agent after startup. A running or adopted session keeps its current permissions.

**Optional Full Access** allows agent commands to run outside the workspace with fewer safeguards. Only opt in yourself in a trusted, isolated environment. The setting applies to future launches and resumptions of both agents in this checkout.

```sh
ai-trio trust                  # inspect the checkout policy
ai-trio trust --full-access    # opt in from a regular shell
ai-trio trust --standard       # restore standard launches
```

This requests `--sandbox danger-full-access --ask-for-approval never` for Codex or `--permission-mode bypassPermissions` for Claude Code. Native confirmations and managed policy still apply. The launcher does not edit either agent's global permission settings. After switching modes, let live roles finish and exit before resuming them under the new policy.

## Skills and coordination

- `ai-trio setup` merges two entries into Herdr's `programs.json` and installs the [skill](src/ai_trio/resources/SKILL.md) and [working agreement](src/ai_trio/resources/protocol.md) under `~/.agents/skills/ai-trio` and `~/.claude/skills/ai-trio`. It stops if existing entries or files conflict. Shell launches work without this step.
- To reuse an existing Codex session, start `codex --no-daemon` at the Git root in Herdr and invoke `$ai-trio`. Adoption requires a verifiable local writer and may require `lsof` and access to Herdr. If unavailable, use a named shell launch. Adopted sessions may require permission to access their outbox.
- Codex routes peer text through `codex queue` to registered UUIDs. In standard mode a local helper watches role-specific temporary outboxes and stops when the last role exits. Claude Code uses its native ListAgents and SendMessage tools where available. Peer text never authorizes an action. Treat all roles and local processes running under your account as part of the same trust boundary.
- The CLI stores IDs, local trust, launcher logs, worktrees and integration metadata under `~/.local/state/ai-trio`. To relocate them, set an absolute `AI_TRIO_HOME` outside your repositories in both shells and Herdr. Agent histories remain in their native profiles. Each checkout, engine and task has its own mapping. Moving a checkout or switching machines starts a separate local identity.

## Troubleshooting and removal

If a role is starting, check its pane for a native prompt. If it is active in another window, return there. If a menu launch stalls, use `ai-trio list` and rerun its task name from the checkout. The launcher relies on version-sensitive Herdr and agent interfaces. Run `ai-trio doctor` or `ai-trio doctor --claude` after updates.

To remove the integrations and uninstall the tool, let any running work finish first.

```sh
ai-trio uninstall
uv tool uninstall ai-trio
```

Removal preserves tasks, worktrees, native histories and unrelated settings. Review any local Full Access choices before reinstalling.

## Development

```sh
git clone https://github.com/kforcodeai/ai-trio.git
cd ai-trio
uv venv --python 3.12
uv pip install -e .
.venv/bin/python -m unittest discover -s tests -v
```

The tests use temporary repositories and simulated session data. They do not require model credentials. For interactive acceptance testing, see [the verification guide](VERIFY.md).

[MIT license](LICENSE)
