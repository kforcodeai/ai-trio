# Git workspaces with aiws

Use the same task names across repositories and keep each checkout in one place. Git and Python 3.11+ are enough on macOS or Linux. You can use any terminal or editor. Herdr and agent authentication are optional for these commands.

## Start here

From the project where you want to work, run the following.

```sh
aiws check
aiws new fix-login --branch fix/login
aiws
cd "$(aiws path fix-login)"
```

Edit the checkout in your IDE. In another terminal, run `aiws mon` to watch progress, or `aiws diff fix-login` to review files. You can run both commands from outside a repository.

To use the same checkout with AI Trio, start `ai-trio fix-login` in the **original repository**. Worker runs `ai-trio-launch workspace` to get the existing path. The checkout, Worker CLI and task name must match. With a configured team, `aiws new` uses the saved or configured Worker. Use `--tool` to override it or to select a common Worker across projects with different settings. For a Claude Code trio use `aiws new fix-login --tool claude` and `ai-trio fix-login --claude`. For Cursor, pair `aiws new fix-login --tool cursor` with `ai-trio fix-login --cursor`.

## Commands

| Run | Result |
| --- | --- |
| `aiws` | List registered worktrees, tool, task, repo, branch, commit and local changes. Paths outside the managed workspace are labeled `outside`. |
| `aiws mon` | Refresh every three seconds. P, W and R mean the role is open. A dot means closed. A dash means no registered trio. These indicators show session presence, not whether the agent is busy. |
| `aiws mon --once` | Print a snapshot. Redirecting output does this automatically. Use `--interval 5` to change the refresh period. |
| `aiws diff [TASK]` | Choose a checkout, then pick files by number. Press q in the pager to return, then q at the prompt to exit. |
| `aiws new TASK [REPO ...]` | Create or reuse one worktree per repo. The default is the configured Worker (otherwise Codex) and a detached checkout at the reference HEAD. Use `--branch NAME` to create a new branch. |
| `aiws check [REPO ...]` | Detect uncommitted files, unexpected branches and Git operations in progress. |
| `aiws sync [REPO ...]` | Preview the upstream and update strategy offline. Add `--apply` to fetch and fast-forward eligible checkouts. |
| `aiws doctor` | Inspect saved configuration, stale Git registrations, missing or orphaned directories and broken compatibility links. No repairs are attempted. |
| `aiws clean TASK` | Check if one worktree can be retired. The preview prints the exact confirmation command. |
| `aiws collect` | Preview collecting recognized Codex, Claude and Cursor worktrees into the workspace. Old paths become symbolic links when applied. |
| `aiws root` / `aiws path TASK` | Print the workspace directory or a single worktree path. |
| `aiws scratch TOOL TASK` | Create and print a task scratch directory for evidence or logs. |
| `aiws prepare TOOL TASK` | Reserve a destination for a manual `git worktree add`. This does not run Git checkout or launch a session. |

All commands are also available as `ai-trio ws …` or `ai-trio-launch ws …` from the same installation. For automation, use `aiws diff TASK --plain`. It shows tracked changes from the saved starting commit through the current working copy, including changes already committed. It lists untracked paths without dumping their contents. In interactive mode, select an untracked file to preview it. Older and external worktrees without a recorded base compare against HEAD. A collected tree records its HEAD at collection.

## Work across repositories

```sh
aiws check ./api ./web
aiws new auth ./api ./web --branch feature/auth
aiws diff auth
aiws path codex/auth/api
aiws path codex/auth/web
aiws check --all
```

Use paths to local Git repositories. Nested directories and linked worktrees resolve to the primary checkout for `new`, `sync` and `check`. Without paths these commands target the current repo. For checks and synchronization, `--all` selects known repos plus the current one. A multi-repo task groups checkouts for review. Each trio still belongs to its own project. A matching name in another project grants no access to it.

Rerunning `new` preserves edits and refuses a conflicting branch. It checks all destinations before it creates the first tree. If Git fails partway through a batch, successful checkouts stay in place. Resolve the error and rerun the command. Use the exact identifier printed by `aiws` when a name matches multiple repos. A second repo with the same folder name gets a checkout-specific suffix.

## Reference repositories and cleanup

- The expected branch comes from the local `origin/HEAD` or a single local `main` or `master`. Use `--branch release` for a different reference branch. Sync requires a same-name remote tracking branch. It rechecks the checkout after fetching. It skips dirty, ahead or divergent histories and never stashes, resets or pushes. Each repo is checked independently. A blocked repo makes the command exit nonzero.
- Preview `aiws clean auth` before using `aiws clean codex/auth/api --apply`. Cleanup checks the checkout identity, Git locks, active sessions, working directories, changed, untracked and ignored files, and whether a branch, remote ref or tag contains HEAD. Close tools using the checkout first. macOS uses `lsof`. Linux uses `/proc` when available, warns if it cannot inspect some working directories, and stops if none are visible. These checks cannot detect every editor buffer or background process. Cleanup keeps branches, task history and scratch files.
- `aiws collect --apply` moves eligible linked worktrees under known tool folders and leaves links. It skips unrecognized locations. To target one manually, preview `aiws collect --from /path/to/tree --tool cursor --task auth`, then repeat with `--apply`. Only move idle checkouts on the same volume. Review path-dependent configuration and relative links first. The tool attempts to roll back if link creation fails.
- Use only trusted local repositories. Git commands can execute local hooks. Workspace commands do not change agent permissions.

## Storage and portability

By default, `aiws root` is `~/.local/state/ai-trio/workspace`. Newly created trees use `TOOL/worktrees/TASK/REPO` inside it. Version 0.1.0 worker checkouts are reused where they are. The tool finds the current Git repository and remembers projects with saved trios or managed worktrees. It does not scan your disk.

For a visible location, set `AI_TRIO_HOME` **before first use** in both your shell and Herdr, for example `export AI_TRIO_HOME="$HOME/Developer/ai-tools"`. Use an absolute path outside all repos. This selects a separate local profile for both tools, including checkout permissions, task metadata and workspace storage. Changing it later does not migrate any work. Keep separate profiles for unrelated environments if desired.
