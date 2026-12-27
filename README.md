# AI Trio

Manage Git worktrees across repositories with [`aiws`](WORKSPACES.md), or open a planner, worker and reviewer in one [Herdr](https://herdr.dev/) tab. Choose Codex CLI, Claude Code or Cursor Agent for each role. Each pane has its own conversation. Give the task to **Planner** and follow the implementation and review as they happen.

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

Use Python 3.11+, Git and [uv](https://docs.astral.sh/uv/). The workspace commands run on macOS and Linux without Herdr, model credentials or a hosted Git provider. Install the current branch for workspace commands and Cursor support. The original v0.1.0 tag predates these features.

Already have `ai-trio` or `aiws`? [Install alongside it](#keep-an-existing-launcher-or-workspace-manager) to keep your commands. For a fresh install, run

```sh
uv tool install git+https://github.com/kforcodeai/ai-trio.git
ai-trio --help
```

Look for **Quick start** and `ai-trio init --global` in the help output. If the shell cannot find the command, run `uv tool update-shell` and open a new terminal.

### Keep an existing launcher or workspace manager

If `ai-trio init` opened tabs, an older launcher probably treated `init` as a task name. Check `type -a ai-trio` before retrying. If available, `ai-trio-launch --help` and `ai-trio-launch doctor` let you inspect the portable installation directly. Doctor compares paths without running another copy of the launcher.

To install alongside an existing `ai-trio` or `aiws`, use a dedicated directory. From a clone of this repository, run

```sh
./scripts/install-alongside
export PATH="$HOME/.local/share/ai-trio/alongside/bin:$PATH"
ai-trio --help
```

The script leaves existing executables, sessions and shell startup files untouched. It links the previous `ai-trio` executable as `ai-trio-legacy` when it finds one on PATH. Use `ai-trio-legacy` for old tasks and `ai-trio ws` for portable worktrees. Your existing `aiws` stays on PATH. If a shell alias or function overrides `ai-trio`, use `ai-trio-launch` directly.

The export applies to this shell. To keep it, add it to your shell profile. To switch back, remove that export and open a fresh shell. To update the isolated installation, rerun the script from the updated checkout.

## Manage workspaces

```sh
# In your project
aiws check
aiws new fix-login
aiws mon
aiws diff fix-login
```

Use `aiws new fix-login ./api ./web` for a multi-repo task. Each repo gets its own checkout. A trio started with the same name and Worker CLI from the original project reuses its worker checkout. [See all workspace commands](WORKSPACES.md), including protected cleanup, collection and fast-forward sync.

## Run interactive trios

Install [Herdr Desktop and core](https://herdr.dev/download/). Put `herdr-app`, `hc` and the agent CLIs you want to use on PATH. Sign in to each selected CLI. With no config file, all three roles use Codex.

## Choose a CLI for each role

Run `ai-trio init` anywhere inside a Git checkout. It creates **`.ai-trio.toml`** at the root without opening any tabs. The starter file assigns one CLI to each role.

```toml
planner = "cursor"
worker = "codex"
reviewer = "claude"
```

Use any combination of `cursor` (Cursor Agent), `codex` (Codex CLI) and `claude` (Claude Code). Repeat a value to use one CLI for multiple roles. Give each role one name. Commands, extra arguments and permission settings are rejected.

```sh
ai-trio config                # show the file and the team for new tasks
ai-trio doctor                # check the selected CLIs
ai-trio fix-login             # open the three panes
```

For a personal default across projects, run `ai-trio init --global` and edit `~/.config/ai-trio/config.toml` (or `$XDG_CONFIG_HOME/ai-trio/config.toml`). A project file takes precedence as a whole. Both init commands preserve existing files.

Each configured task saves its CLI choices. Run `ai-trio fix-login` again to resume, even after editing the file. Use `ai-trio status fix-login` to check the saved team. Choose a fresh task name to use a changed configuration. The Worker CLI owns the worktree, so `aiws new fix-login` uses Codex in this example.

To add the launcher to Herdr, run the optional setup once.

```sh
ai-trio setup
```

**Compatibility** · The original interactive path was tested on Apple Silicon macOS with Herdr Desktop 0.1.21, hc 0.1.23, Codex CLI 0.178.0 and Claude Code 2.1.351. Linux desktop support is experimental. Native Windows and remote Herdr machines are outside this release. Cursor support is experimental. The CLI handshake and simulated conversations have been tested. Signed-in Cursor operation still needs live verification. AI Trio has no third-party Python runtime dependencies.

## Start a task

From any directory inside a Git checkout, choose one command.

```sh
ai-trio                       # default task with the configured team
ai-trio fix-login             # named task with the configured team
ai-trio quick --codex         # all three roles use Codex for this task
ai-trio fix-login --claude    # separate Claude Code trio
ai-trio fix-login --cursor    # separate Cursor trio
```

In Herdr, open a local project and select **+ → AI Trio** to use its configuration. **AI Trio · Codex**, **AI Trio · Claude Code** and **AI Trio · Cursor** each use a single CLI for all roles. Each menu selection starts a fresh task in the current project. Click an existing tab to go back. If Herdr's menu cannot find the program, check that `ai-trio-launch` is on the login shell's PATH.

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

For a single-CLI override, use the same flag when restoring the task. If a mixed task already occupies that Worker name, choose another name for the override. Choose names up to 48 characters starting with a letter or digit, using letters, digits, dashes and underscores. CLI command names are reserved.

A worker requests a worktree when it needs to edit files. It reuses a matching aiws checkout if one exists. Otherwise Git creates a detached worktree at the main checkout's current HEAD. Commit or otherwise preserve work there before removing the worktree. The launcher never automatically resets or removes it. In standard mode, Git operations or worktree access may require a native permission decision. You can also prepare the worktree from a regular shell with the command above.

## Cursor

Run `cursor-agent login` once, then `ai-trio doctor --cursor`. The Herdr menu also offers sign-in on first use. If Cursor requires workspace trust, run `cursor-agent` interactively in the project root, review the request yourself and exit before retrying.

Herdr panes running Cursor use its ACP interface. Enter tasks in Planner after all three roles connect. Each Cursor pane supports `/status`, `/cancel` and `/quit`. If a tool asks for permission, read the request in its pane. Enter the displayed code to allow that one action or press Enter to decline. Peer handoffs wait until the current turn finishes.

Restore a configured task with `ai-trio fix-login`. Add `--cursor` for a Cursor-only override. An empty conversation that Cursor never saved can get a new ID. If a conversation that received work is missing, the launcher stops. Cursor keeps its own model and permission settings, including when the checkout has Full Access enabled for other engines.

In the Cursor editor, run `/ai-trio` after setup to use the current chat as Planner with two native subagents. This mode needs the editor’s subagent tools. Choose the Herdr menu for three persistent terminal sessions and mixed CLIs.

## Review with Plannotator

Install [plannotator-tui](https://github.com/plannotator/plannotator-tui/releases) on PATH. From a local trio pane or a shell in the original checkout, inspect routing first with `--check`. The saved team determines whose transcript to read. Feedback goes to the original Planner, even when the reviewed reply came from another CLI.

```sh
ai-trio annotate worker --task fix-login --check
ai-trio annotate worker --task fix-login
ai-trio review diff --task fix-login
ai-trio review plan --task fix-login --file plan.md
```

For shortcuts, start Herdr once and run `ai-trio setup --reviews`. This adds six commands to the **AI Trio** palette. Setup stops on conflicting keys. On macOS hold **Control + Command** and press a key in a local trio pane.

| Key | CLI equivalent | Opens |
| --- | --- | --- |
| P, W, R | `ai-trio annotate planner`, `worker` or `reviewer` | The selected role’s latest completed reply |
| D | `ai-trio review diff` | Changes in the worker checkout |
| A | `ai-trio review plan` | Planner’s plan or latest reply |
| E | `ai-trio review evidence` | Reviewer’s evidence or latest reply |

In the overlay, select text and press `c` to comment, `E` to send notes to the original Planner or `q` to close. Reopen a review if Planner restarted. Comments carry no approval for publishing or other gated actions.

The default diff uses the worker checkout from `aiws`. To review another managed checkout for the same project and Worker CLI, use `--worktree PATH` once or save it with `ai-trio review bind --task NAME --worktree PATH`. A changed worker identity or replaced directory invalidates a saved binding.

Use the Worker CLI as `TOOL` for all three roles. Role scratch folders live at `$(aiws scratch TOOL TASK)/PROJECT_KEY/ROLE`. The overlay reads `plan.md` from Planner or `evidence.md` from Reviewer when present. You can instead supply `--file PATH`. Cursor saves its last completed reply as Markdown in each role’s folder. Plannotator history stays in Planner’s folder.

## Reasoning effort

For Codex and Claude Code, on launch and resume, the planner requests `xhigh` reasoning. The worker and reviewer request `high`. The same settings apply in Codex Plan mode. Use a model that supports both levels. Existing open or adopted sessions keep their current effort. Higher effort can increase latency and usage.

## Permissions

Standard launches use Codex `workspace-write` with approval `on-request` or Claude Code's `default` mode. Check the actual mode in the agent after startup. A running or adopted session keeps its current permissions.

**Optional Full Access** allows agent commands to run outside the workspace with fewer safeguards. Only opt in yourself in a trusted, isolated environment. The setting applies to future launches and resumptions of Codex and Claude Code in this checkout.

```sh
ai-trio trust                  # inspect the checkout policy
ai-trio trust --full-access    # opt in from a regular shell
ai-trio trust --standard       # restore standard launches
```

This requests `--sandbox danger-full-access --ask-for-approval never` for Codex or `--permission-mode bypassPermissions` for Claude Code. Native confirmations and managed policy still apply. The launcher does not edit either agent's global permission settings. After switching modes, let live roles finish and exit before resuming them under the new policy.

## Skills and coordination

- `ai-trio setup` merges the configured launcher and three single-CLI entries into Herdr's `programs.json` and installs the [skill](src/ai_trio/resources/SKILL.md) and [working agreement](src/ai_trio/resources/protocol.md) under `~/.agents/skills/ai-trio` and `~/.claude/skills/ai-trio`. It also installs two editor roles under `~/.cursor/agents`. It stops if existing entries or files conflict. Shell launches work without this step.
- With a Codex Planner, to reuse an existing Codex session, start `codex --no-daemon` at the Git root in Herdr and invoke `$ai-trio`. Adoption requires a verifiable local writer and may require `lsof` and access to Herdr. If unavailable, use a named shell launch. Adopted sessions may require permission to access their outbox.
- Codex routes peer text through `codex queue` to registered UUIDs. In standard mode a local helper watches role-specific temporary outboxes and stops when the last role exits. All-Claude trios use native ListAgents and SendMessage. Mixed trios use `ai-trio-launch send ROLE` for every sender. Delivery to Claude Code requires its registered Herdr pane to report idle. Wait for an active turn to finish or resolve a blocked prompt before retrying. Cursor queues handoffs in task-specific inboxes with session and process checks. Peer text never authorizes an action. Treat all roles and local processes running under your account as part of the same trust boundary.
- The CLI stores IDs, local trust, launcher logs, worktrees and integration metadata under `~/.local/state/ai-trio`. To relocate them, set an absolute `AI_TRIO_HOME` outside your repositories in both shells and Herdr. Agent histories remain in their native profiles. Each checkout, engine and task has its own mapping. Moving a checkout or switching machines starts a separate local identity.

## Troubleshooting and removal

If a role is starting, check its pane for a native prompt. If it is active in another window, return there. If a menu launch stalls, use `ai-trio list` and rerun its task name from the checkout. The launcher relies on version-sensitive Herdr and agent interfaces. Run `ai-trio doctor`, `ai-trio doctor --claude` or `ai-trio doctor --cursor` after updates.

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
