/**
 * review-governor — hard concurrency ceiling for endpoint-reviewer subagents.
 *
 * OpenCode subagents always run in the background, so a tool-call semaphore that
 * releases on `execute.after` would be wrong (the call returns immediately while
 * the child keeps working). Instead this plugin:
 *   1. queues `subagent` launches from the orchestrator when 10 reviewers are active,
 *   2. transfers a pending permit to the child session on `session.created`,
 *   3. releases the slot when that child's execution finishes / fails / is interrupted.
 *
 * Configured in opencode.json:
 *   { "package": "./plugins/review-governor", "options": { "maxConcurrentReviewers": 10 } }
 */
import { Plugin } from "@opencode/plugin"

import { ReviewGate } from "./gate"

type JsonRecord = Record<string, unknown>

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null
}

function asAgentId(value: unknown): string {
  if (typeof value === "string") return value.trim()
  if (isRecord(value)) {
    for (const key of ["id", "agentID", "name", "agent"]) {
      if (typeof value[key] === "string") return (value[key] as string).trim()
    }
  }
  return ""
}

function readMax(value: unknown): number {
  const n = typeof value === "number" ? value : Number(value ?? 10)
  if (!Number.isFinite(n)) return 10
  return Math.max(1, Math.min(10, Math.trunc(n)))
}

export default Plugin.define({
  id: "review-governor",
  async setup(ctx) {
    const options = isRecord(ctx.options) ? ctx.options : {}
    const max = readMax(options.maxConcurrentReviewers)
    const orchestratorAgent = typeof options.orchestratorAgent === "string" ? options.orchestratorAgent : "security-review-lead"
    const reviewerAgent = typeof options.reviewerAgent === "string" ? options.reviewerAgent : "endpoint-reviewer"

    const gate = new ReviewGate(max)
    const orchestratorSessions = new Set<string>()
    const controller = new AbortController()
    let disposed = false

    const warn = (message: string, error?: unknown) => {
      if (!disposed) console.warn(`[review-governor] ${message}`, error ?? "")
    }

    const handleEvent = (raw: unknown) => {
      if (!isRecord(raw)) return
      const type = typeof raw.type === "string" ? raw.type : ""
      const data = isRecord(raw.data) ? raw.data : {}
      const sessionID = typeof data.sessionID === "string" ? data.sessionID : ""
      switch (type) {
        case "session.created": {
          const parentID = typeof data.parentID === "string" ? data.parentID : ""
          if (!parentID || !orchestratorSessions.has(parentID)) return
          const agent = asAgentId(data.agent)
          if (agent !== reviewerAgent) return
          if (sessionID && gate.childCreated(sessionID)) {
            console.log(`[review-governor] child ${sessionID} acquired slot (${JSON.stringify(gate.stats())})`)
          }
          break
        }
        case "session.execution.started": {
          if (sessionID) gate.childStarted(sessionID)
          break
        }
        case "session.execution.succeeded":
        case "session.execution.failed":
        case "session.execution.interrupted": {
          if (sessionID) gate.childFinished(sessionID)
          break
        }
        case "session.deleted": {
          if (sessionID) gate.childDeleted(sessionID)
          break
        }
        default:
          break
      }
    }

    // Event stream: session lifecycle drives slot release.
    const pump = (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          handleEvent(event)
        }
      } catch (error) {
        if (!disposed && !controller.signal.aborted) warn("event stream ended unexpectedly", error)
      }
    })()

    const beforeHook = await ctx.tool.hook("execute.before", async (event) => {
      if (event.tool !== "subagent") return
      if (String(event.agent) !== orchestratorAgent) return
      const input = isRecord(event.input) ? event.input : {}
      const target = asAgentId(input.agent ?? input.subagent ?? input.agentID)
      if (target !== reviewerAgent) return

      orchestratorSessions.add(String(event.sessionID))
      const granted = await gate.acquire()
      if (!granted) return
      if (gate.active() > max) {
        // Defensive: should be impossible unless state got corrupted.
        warn(`gate invariant violated: active=${gate.active()} max=${max}`)
      }
      const stats = gate.stats()
      if (stats.waiting > 0 || stats.active >= max) {
        console.log(`[review-governor] launch admitted (${JSON.stringify(stats)})`)
      }
    })

    const afterHook = await ctx.tool.hook("execute.after", async (event) => {
      if (event.tool !== "subagent") return
      if (event.status === "error") {
        // Launch failed before the child session materialised: return the pending permit.
        gate.launchFailed()
      }
    })

    return async () => {
      disposed = true
      controller.abort()
      gate.dispose()
      try {
        await Promise.all([beforeHook.dispose(), afterHook.dispose()])
      } catch (error) {
        warn("cleanup failed", error)
      }
      try {
        await pump
      } catch {
        // already reported
      }
    }
  },
})
