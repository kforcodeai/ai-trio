---
name: ai-trio
description: Coordinate a planner, worker and reviewer in Herdr or the Cursor editor. Use only when the user explicitly invokes ai-trio or requests this three-session workflow.
disable-model-invocation: true
---

# Start or resume a trio

In the **Cursor editor** only, an explicit `/ai-trio` invocation makes this chat Planner. Read the shared agreement and apply the scope, verification, approval and handoff rules. Use native `ai-trio-worker` and `ai-trio-reviewer` subagents instead of terminal registration and messaging. Give each the main checkout, task name, relevant decisions and assignment. Track both IDs, relay their findings and remain the sole user contact. If either role is unavailable, stop and report it. Use `ai-trio-launch ws new TASK --tool cursor` for the worker checkout. When the user wants Herdr panes, use the terminal instructions below.

## Herdr sessions

1. Read [the working agreement](protocol.md). Respect all project instructions, approval gates and organizational policies.
2. In a registered session, run `ai-trio-launch whoami` and retain the role it reports. If a peer is missing, only the Planner may run `ai-trio-launch ensure` from the original checkout.
3. In a standalone Herdr Codex session at the Git root, run `ai-trio-launch ensure` to reuse the active thread as Planner. Keep its current permissions and reasoning effort. Launches and resumes request `xhigh` for the planner and `high` for the worker and reviewer. Remind the user that an adopted planner can select Extra High in `/model`. If requested, pass a simple, literal fresh task name after `ensure`. Require three unique session IDs and verify your role with `ai-trio-launch whoami`.
4. In standalone Claude Code or Cursor Agent, explain that a separate planner will open. Start the trio with `ai-trio-launch --claude` or `ai-trio-launch --cursor` from the project root. Tell the user to work in that planner and stop here.
5. If startup fails, report the actual error. Never silently start nested agents. Never grant trust or approve a prompt for the user.

Codex and Cursor peers send short messages using `ai-trio-launch send worker`, `ai-trio-launch send reviewer` or `ai-trio-launch send planner` with the message on standard input. Use a quoted heredoc delimiter. Claude peers verify the registered names with ListAgents and use SendMessage. Only the registered Planner speaks to the user.
