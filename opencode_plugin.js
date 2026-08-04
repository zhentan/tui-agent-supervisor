import { spawnSync } from "node:child_process"

const events = new Set(["session.created", "session.status", "session.idle"])

export const TuiAgentSupervisor = async () => ({
  event: async ({ event }) => {
    const supervisor = process.env.TUI_AGENT_SUPERVISOR_COMMAND
    const script = process.env.TUI_AGENT_SUPERVISOR_SCRIPT
    if (!supervisor || !script || !process.env.TUI_AGENT_SUPERVISOR_STATE || !events.has(event.type)) return

    spawnSync(supervisor, [script, "hook", "opencode"], {
      env: process.env,
      input: JSON.stringify(event),
      stdio: ["pipe", "ignore", "ignore"],
    })
  },
})
