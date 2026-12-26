# Verifying a release

Use disposable local repositories with at least one commit. Keep existing work open. Use ordinary permissions for the initial checks and inspect any native requests yourself.

| Check | Expected result |
| --- | --- |
| Install a clean build and run `ai-trio setup` twice | One entry per engine. Existing custom programs remain intact |
| Start `ai-trio demo` from a nested directory | One repository space, one task tab, three independent session IDs and three interactive terminals. Planner starts focused on the left |
| Run `ai-trio demo` again | The same UUIDs and process IDs appear. Compare `ai-trio status demo`, `herdr-app ls` and `hc get TERMINAL` |
| Run `ai-trio demo --tabs`, then `ai-trio demo` | Sessions move to separate tabs, then return to the split without restarting |
| Close an idle Worker, then run `ai-trio repair demo` | Worker reopens with the same UUID. Planner and Reviewer retain their processes |
| Run `ai-trio workspace demo` twice | A single detached worktree appears in `git worktree list`. Existing edits in it survive |
| Run the same task name in another checkout | Distinct role IDs, space and checkout-specific settings |
| Use each Herdr menu item | Each starts a fresh trio in the current project. Check the native mode and handle first-run prompts manually |
| Ask Planner to send a unique token through Worker and Reviewer | Each peer sees the correct sender. Planner receives the acknowledgment in its original terminal |
| Uninstall the integrations in the test profile | Managed skills and menu entries disappear. Unrelated entries remain |

## Initial macOS checks

The development run exercised two disposable Git repositories, including a path with a space. It covered a cold Herdr launch, native program entry commands, Codex identity reuse, tab conversion, missing-worker recovery, worktree reuse, and a round trip through all three Codex roles in both standard and Full Access modes.

The Claude Code entry launched three independent processes with the expected arguments. The test ended at Claude's native trust prompt for the new checkout. Interactive Claude messaging and resumption in the portable build remain unverified. Linux CI exercises the noninteractive suite only.


## Cursor and reviews

1. In a disposable project, run `ai-trio doctor --cursor`. Start `ai-trio demo --cursor` and check three distinct IDs with `ai-trio status demo --cursor`. Send a short task to Planner. Verify replies arrive from the correct roles and that a queued handoff cannot answer a permission prompt.
2. After Worker has completed a turn, exit its pane. Run `ai-trio repair demo --cursor` and verify the same conversation returns. A missing used session must stop recovery. Test an unused role separately.
3. Run `ai-trio setup --reviews` in a disposable Herdr profile. Check all six shortcuts and palette entries. Compare `ai-trio annotate worker --task demo --cursor --check` with the actual open Worker and Planner. Inspect the worker diff and an explicit Markdown plan.
4. With a test note, use Plannotator’s Send action and confirm the original Planner receives the note once. Repeat after restarting Planner. The stale callback must refuse to send. Verify uninstall preserves unrelated keys and menus.

The automated suite uses a local ACP test server. When Plannotator is installed, it also checks reply lookup against isolated Codex and Claude transcripts. Run the steps above to verify authenticated service behavior and interactive delivery.

## Mixed CLIs

1. In a disposable checkout, run `ai-trio init`, `ai-trio config` and `ai-trio doctor`. Confirm that the project file selects Cursor, Codex and Claude Code in role order. Use the **AI Trio** Herdr entry or `ai-trio mixed-demo`.
2. Check three distinct sessions and the Worker checkout with `ai-trio status mixed-demo`. Send an assignment to both peers, verify each response, and check that an annotation on Reviewer routes back to Planner. A blocked Claude pane must reject a handoff.
3. Change the file and restore the original task. Confirm the same CLI choices and session IDs. Start a different task and verify the new assignments.
