/**
 * review-governor — concurrency gate for endpoint-reviewer subagents.
 *
 * OpenCode subagents always run in the background, so a tool-call semaphore that
 * releases on `execute.after` would be wrong (the call returns immediately while
 * the child keeps working). Instead this plugin:
 *   1. queues `subagent` launches from the orchestrator when the configured number
 *      of reviewers are active,
 *   2. transfers a pending permit to the child session on `session.created`,
 *   3. releases the slot when that child's execution finishes / fails / is interrupted.
 *
 * The cap is read from `review.max_concurrent_reviewers` in `security-review/config.yaml`
 * (the single source of truth shared with `reviewctl claim`). The `maxConcurrentReviewers`
 * option in opencode.json is only a legacy fallback when that file cannot be read.
 */
import { Plugin } from "@opencode/plugin"

import { resolveMaxConcurrentReviewers } from "./config"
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

export default Plugin.define({
  id: "review-governor",
  async setup(ctx) {
    const options = isRecord(ctx.options) ? ctx.options : {}
    const resolved = resolveMaxConcurrentReviewers(ctx, options)
    const max = resolved.max
    const orchestratorAgent = typeof options.orchestratorAgent === "string" ? options.orchestratorAgent : "security-review-lead"
    const reviewerAgent = typeof options.reviewerAgent === "string" ? options.reviewerAgent : "endpoint-reviewer"

    const gate = new ReviewGate(max)
    console.log(`[review-governor] max concurrent reviewers = ${max} (source: ${resolved.source})`)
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
