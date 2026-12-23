/**
 * Concurrency gate for endpoint-reviewer subagents.
 *
 * State model:
 *   pending  = admitted launches whose child session has not been created yet
 *   children = created reviewer child sessions, in "starting" | "running" | "idle"
 *   active   = pending + children that are not idle
 *
 * A child keeps its slot from creation until its execution finishes, closing the
 * gap between "tool call returned" and "child started". The gate is intentionally
 * independent of OpenCode runtime types so it can be unit-tested with Node.
 */
export type ChildState = "starting" | "running" | "idle";

export interface GateStats {
  active: number;
  pending: number;
  running: number;
  idle: number;
  waiting: number;
  max: number;
}

export class ReviewGate {
  readonly max: number;
  private pending = 0;
  private children = new Map<string, ChildState>();
  private waiters: Array<(granted: boolean) => void> = [];
  private disposed = false;

  constructor(max: number) {
    if (!Number.isInteger(max) || max < 1 || max > 10) {
      throw new RangeError(`maxConcurrentReviewers must be an integer in 1..10, got ${String(max)}`);
    }
    this.max = max;
  }

  active(): number {
    let count = this.pending;
    for (const state of this.children.values()) {
      if (state !== "idle") count += 1;
    }
    return count;
  }

  stats(): GateStats {
    let running = 0;
    let idle = 0;
    for (const state of this.children.values()) {
      if (state === "running") running += 1;
      else if (state === "idle") idle += 1;
    }
    return {
      active: this.active(),
      pending: this.pending,
      running,
      idle,
      waiting: this.waiters.length,
      max: this.max,
    };
  }

  /** Wait until a reviewer slot is available. Returns false only if the gate was disposed. */
  acquire(): Promise<boolean> {
    if (this.disposed) return Promise.resolve(false);
    if (this.waiters.length === 0 && this.active() < this.max) {
      this.pending += 1;
      return Promise.resolve(true);
    }
    return new Promise<boolean>((resolve) => {
      this.waiters.push(resolve);
    });
  }

  /**
   * Register a child session created under a tracked orchestrator.
   * Returns true when the child consumed a pending permit and is tracked.
   */
  childCreated(sessionID: string): boolean {
    if (this.disposed || this.children.has(sessionID)) return false;
    if (this.pending <= 0) return false; // not launched through this gate
    this.pending -= 1;
    this.children.set(sessionID, "starting");
    this.drain();
    return true;
  }

  childStarted(sessionID: string): void {
    if (this.children.has(sessionID)) this.children.set(sessionID, "running");
  }

  /** Mark a tracked child idle and hand its slot to the next waiter. */
  childFinished(sessionID: string): void {
    const state = this.children.get(sessionID);
    if (!state || state === "idle") return;
    this.children.set(sessionID, "idle");
    this.drain();
  }

  childDeleted(sessionID: string): void {
    const state = this.children.get(sessionID);
    if (!state) return;
    this.children.delete(sessionID);
    if (state !== "idle") this.drain();
  }

  /** A launch failed before (or without) creating a child: release its pending permit. */
  launchFailed(): void {
    if (this.pending > 0) {
      this.pending -= 1;
      this.drain();
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    const pendingWaiters = this.waiters.splice(0);
    for (const resolve of pendingWaiters) resolve(false);
    this.pending = 0;
    this.children.clear();
  }

  private drain(): void {
    if (this.disposed) return;
    while (this.waiters.length > 0 && this.active() < this.max) {
      const resolve = this.waiters.shift()!;
      this.pending += 1;
      resolve(true);
    }
  }
}
