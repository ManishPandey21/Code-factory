// Shapes returned by the factory's read-only loopback API (ledger_view.py /
// control_plane_api.py). Field names mirror the Python payloads exactly.

export type TicketState =
  | 'PENDING' | 'RUNNING' | 'REVIEWING' | 'READY' | 'AWAITING_HUMAN'
  | 'BLOCKED' | 'MERGED' | 'REJECTED';

export type Priority = 'critical' | 'high' | 'medium' | 'normal';

export interface GateItem {
  /** `${ticket}:${need}`, unique within one queue response; the console selects by it. */
  key: string;
  /** A ticket id, or for goal and proposal decisions the same string as `subject`. */
  ticket: string;
  /** Set only on goal and proposal decisions: `proposal:<id>` or `goal:<id>`. */
  subject?: string;
  /** The goal a goal or proposal decision belongs to. */
  goal?: string;
  state: TicketState | GoalState | ProposalState;
  need: string;
  detail: string;
  command: string | null;
  category: string;
  priority: Priority;
  title: string | null;
  role: 'backend' | 'frontend' | 'critical' | null;
  risk: string | null;
  head: string | null;
  attempts: number | null;
  updated: number;
}

export type GoalState = 'OPEN' | 'COMPLETE_PROPOSED' | 'CLOSED' | 'ABANDONED';
export type ProposalState = 'PROPOSED' | 'APPROVED' | 'REJECTED' | 'INVALID';

/** A person's decision template; {reviewer} and {note} are filled in by the UI. */
export type DecisionCommand = string[];

export interface Proposal {
  id: string;
  goal_id: string;
  run: number;
  state: ProposalState;
  /**
   * The proposed ticket. An INVALID proposal keeps what the planner wrote, which may lack fields
   * or not be an object at all: the console keeps only the fields that have the right type, and
   * shows null when nothing usable is left.
   */
  ticket: Partial<TicketSpec & { goal: string; supersedes: string[] }> | null;
  rationale: string;
  /** Record references as the planner wrote them: `asset:<n>`, `exploration:<n>`, `ticket:<id>`, or anything else. */
  derived_from: unknown[];
  reason: string | null;
  decided_by: string | null;
  note: string | null;
  created: number;
  decided: number | null;
  supersedes: { id: string; title: string | null; state: TicketState; error: string | null }[];
  /** Each derived_from reference with the exact row it names, resolved by the API; `found` is false for an unknown one. */
  derived: DerivedRecord[];
  commands: Partial<Record<'approve' | 'reject', DecisionCommand>>;
}

export type DerivedRecord =
  | { ref: string; kind: 'asset'; id: string; found: true;
      record: { id: number; goal_id: string | null; ticket_id: string; kind: string; name: string; path: string | null; source: string; status: string } }
  | { ref: string; kind: 'exploration'; id: string; found: true;
      record: { id: number; goal_id: string | null; ticket_id: string; attempt: number; outcome: string; verdict: string | null; fingerprint: string; summary: string } }
  | { ref: string; kind: 'ticket'; id: string; found: true;
      record: { id: string; title: string | null; state: TicketState; goal: string | null } }
  | { ref: string; kind: string | null; id: string; found: false; record: null };

/** What a merged or ready candidate added, recorded by the controller from evidence. */
export interface GoalAsset {
  id: number; goal_id: string | null; ticket_id: string; head_sha: string;
  kind: string; name: string; path: string | null; source: string; status: string; at: number;
}

/** What an attempt tried and how it ended, recorded by the controller. */
export interface GoalExploration {
  id: number; goal_id: string | null; ticket_id: string; attempt: number; head_sha: string | null;
  outcome: string; verdict: string | null; fingerprint: string; summary: string; at: number;
}

export interface GoalDetail {
  id: string;
  goal: { id: string; objective: string; acceptance: string[]; paths: string[]; [key: string]: unknown };
  state: GoalState;
  planner_runs: number;
  last_digest: string | null;
  tickets: { id: string; title: string | null; state: TicketState; attempts: number }[];
  assets: GoalAsset[];
  exploration: GoalExploration[];
  proposals: Proposal[];
  commands: Partial<Record<'close' | 'reopen' | 'replan' | 'abandon', DecisionCommand>>;
}

export interface QueueResponse { items: GateItem[] }

export interface CheckCounts {
  status: string;
  total: number;
  passed: number;
  failed: number;
  skipped: number;
  tests?: { id: string; status: string }[];
}

export interface LensCheck {
  id: string;
  counts: CheckCounts | null;
  negative_control: CheckCounts | null;
}

export interface Lens {
  verdict: 'PASS' | 'CHANGES_REQUIRED' | 'INCONCLUSIVE' | null;
  findings: unknown[];
  reviewed_head: string | null;
  checks: LensCheck[];
  acceptance_tests: { acceptance: number; tests: { check: string; test: string }[] }[] | null;
}

export interface Approval {
  head: string;
  risk_digest: string;
  reviewer: string;
  note: string;
  at: number;
  decided_by?: 'policy';
}

export interface LedgerEvent {
  sequence: number;
  state: TicketState;
  at: number;
  details: Record<string, unknown>;
}

export interface JournalEvent {
  at: number;
  event: 'plan' | 'step' | 'stop';
  action?: string;
  ticket?: string;
  returncode?: number;
  detail?: string | null;
  reason?: string;
  round?: number;
}

export interface TicketSpec {
  id: string;
  title: string;
  description: string;
  acceptance: string[];
  paths: string[];
  depends_on: string[];
  role: string;
  spec?: Record<string, { impact?: string; acceptance?: string[]; not_applicable?: string }>;
}

export interface ContextBoundary {
  sequence: number;
  action: 'compact_boundary';
  layer: 'snip' | 'microcompact' | 'collapse' | 'autocompact';
  trigger: 'budget' | 'prompt_too_long';
  before_tokens: number;
  after_tokens: number;
  items: { id: string; sha256: string; source: string | null }[];
  context_file: string;
  context_sha256: string;
  summary_file: string | null;
  summary_sha256: string | null;
  covers?: string[];
}

export interface TicketDetail {
  id: string;
  state: TicketState;
  ticket: TicketSpec;
  attempts: number;
  head: string | null;
  base: string | null;
  branch: string | null;
  worktree: string | null;
  error: string | null;
  pr_url: string | null;
  hold_reason: string | null;
  hold_version: number;
  review: { verdict: string | null; lenses: Record<string, Lens> };
  risk: {
    level: string | null;
    requires_human: boolean | null;
    assessor_requested_human: boolean | null;
    rationale: string | null;
    digest: string | null;
  } | null;
  approval: Approval | null;
  context: { breaker: { open: boolean; failures: number }; boundaries: ContextBoundary[] };
  diff: { files: string[]; stat: string; patch: string; truncated: boolean };
  logs: { directory: string | null; files: { name: string; bytes: number }[]; tails: Record<string, string | null> };
  events: LedgerEvent[];
  autopilot: JournalEvent[];
  commands: Partial<Record<'approve' | 'reject' | 'hold' | 'release' | 'retry' | 'publish' | 'refresh', string[]>>;
  not_instrumented: string[];
}

export interface Snapshot {
  coordinator_locked: boolean;
  recorded_at: number;
  tickets: { id: string; state: TicketState; title: string }[];
}

export type Phase = 'pending' | 'in_progress' | 'blocked' | 'done' | 'failed';

export interface Holder {
  kind: 'human' | 'builder' | 'reviewer' | 'controller' | 'autopilot';
  key: string;
  reason: string;
}

export interface GraphNode {
  id: string;
  title: string;
  role: string | null;
  state: TicketState;
  phase: Phase;
  depends_on: string[];
  unmet: string[];
  attempts: number;
  head: string | null;
  risk: string | null;
  verdicts: Record<string, string | null>;
  held: boolean;
  hold_reason: string | null;
  pr_url: string | null;
  error: string | null;
  updated: number;
  holder: Holder | null;
  agents: string[];
  needs_human: boolean;
  layer: number;
  goal: string | null;
}

/** A planner proposal still waiting on the owner. Not a ticket until approved. */
export interface ProposalNode {
  id: string;
  kind: 'proposal';
  goal: string;
  state: 'PROPOSED';
  title: string | null;
  role: string | null;
  depends_on: string[];
  rationale: string;
  run: number;
  created: number;
  layer: number;
}

export interface GraphGoal {
  id: string;
  state: GoalState;
  objective: string | null;
  planner_runs: number;
  tickets: string[];
  proposals: string[];
}

export interface GraphEdge { from: string; to: string; met: boolean; known: boolean; proposed?: boolean }

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  goals: GraphGoal[];
  proposals: ProposalNode[];
  configuration_loaded: boolean;
  not_instrumented: string[];
}

export type FloorWindow = 3600 | 86400 | 604800;

export interface FloorBucket { start: number; passed: number; to_human: number; failed: number }

export interface FloorResponse {
  now: number;
  window_seconds: FloorWindow;
  bucket_seconds: number;
  heartbeat: {
    last_event_at: number | null;
    controller_active: boolean;
    autopilot_active: boolean;
    autopilot_last: { at: number; event: string; reason?: string | null; rounds?: number | null; action?: string | null; ticket?: string | null } | null;
  };
  throughput: {
    ready: number; merged: number; failed: number; first_pass: number;
    median_lead_seconds: number | null; lead_samples: number;
    median_merge_wait_seconds: number | null; merge_samples: number;
    median_human_wait_seconds: number | null; human_wait_samples: number;
  };
  waiting_on_human: { count: number; oldest_seconds: number | null };
  wip: Partial<Record<TicketState | 'HELD', number>>;
  total_tickets: number;
  series: FloorBucket[];
  recent: { sequence: number; ticket: string; title: string | null; state: TicketState; previous: TicketState | null; at: number }[];
  not_instrumented: string[];
}

export interface AuditEvent {
  sequence: number;
  ticket: string;
  title: string | null;
  state: TicketState;
  previous: TicketState | null;
  at: number;
  type: string;
  actor: string;
  summary: string;
  details: Record<string, unknown>;
}

/** One event from `audit?sequence=N`: the list row without the ticket title, which only the list joins in. */
export type AuditEventDetail = Omit<AuditEvent, 'title'>;

export interface IntegrityCheck { id: string; ok: boolean; pending?: boolean; detail: string }

export interface AuditResponse {
  events: AuditEvent[];
  matched: number;
  total: number;
  next_before: number | null;
  facets: { type: Record<string, number>; actor: Record<string, number>; ticket: Record<string, number> };
  integrity: {
    checks: IntegrityCheck[];
    events: number;
    high_water: number;
    digest: string;
    digest_through: number;
    tamper_evident: boolean;
    chain: { status: 'sealed' | 'broken' | 'empty' | 'unsealed'; sealed: number; backfilled: number; problems: string[] };
    note: string;
  };
}

export interface AuditFilters { q: string; ticket: string; type: string; actor: string }

export interface WorktreeStatus {
  ticket: string;
  title: string;
  state: TicketState;
  path: string;
  branch: string | null;
  recorded_head: string | null;
  worktree_head: string | null;
  exists: boolean;
  registered: boolean;
  dirty_files: number | null;
  status: 'active' | 'retained' | 'dirty' | 'drifted' | 'missing' | 'prunable';
}

export interface WorktreesResponse {
  worktrees: WorktreeStatus[];
  earlier_attempts: { path: string; branch: string | null; head: string | null; ticket: string }[];
  orphans: { path: string; branch: string | null; head: string | null }[];
}

export interface PlannerRun {
  goal: string;
  run: number;
  at: number;
  outcome: 'ran' | 'failed';
  error: string | null;
  proposals: string[];
}

export interface AgentRoute {
  key: string;
  kind: 'builder' | 'reviewer' | 'risk_assessor' | 'planner';
  provider: string;
  model: string | null;
  effort: string | null;
  active: string[];
  assigned: string[];
  status: 'active' | 'idle';
  /** The planner only: its counted runs, from the goal ledger events. */
  runs?: PlannerRun[];
}

export interface AgentsResponse {
  agents: AgentRoute[];
  controller: { key: string; kind: string; status: 'active' | 'idle'; detail: string; last_event?: { at: number; event: string; reason?: string } | null }[];
  subagent_budget: number;
  configuration_loaded: boolean;
  not_instrumented: string[];
}

export interface AgentRun {
  id: string;
  directory: string;
  prefix: string;
  ticket: string;
  title: string | null;
  current_attempt: boolean;
  role: 'builder' | 'review' | 'risk' | 'compactor';
  lens: string | null;
  agent: string;
  started: number;
  finished: number | null;
  seconds: number | null;
  status: 'finished' | 'running' | 'no_result';
  verdict: string | null;
  summary: string | null;
  files: Partial<Record<'log' | 'prompt' | 'result', number>>;
}

export interface Invocation {
  invocation: string;
  command: string;
  preview: boolean;
  started?: number;
  finished?: number;
  seconds?: number;
  exit_code?: number;
  outcome: 'ok' | 'failed' | 'error' | 'interrupted' | 'running' | 'no_finish';
}

export interface RunsResponse { runs: AgentRun[]; invocations: Invocation[]; not_instrumented: string[]; timing_source: string }

export interface RunLog { directory: string; prefix: string; kind: 'log' | 'prompt' | 'result'; bytes: number; truncated: boolean; modified: number; text: string }

/** A model login saved from Settings. The API never returns the key or token itself. */
export interface LoginKind { kind: 'oauth_token' | 'api_key'; variable: string; label: string }
export interface ProviderLogin {
  provider: 'claude' | 'codex';
  kinds: LoginKind[];
  saved: { kind: LoginKind['kind']; variable: string; saved_at: string | null } | null;
  /** Login variables already set where the factory API runs, by name only. */
  environment: string[];
}
export interface CredentialsResponse { file: string; problem: string | null; providers: ProviderLogin[] }
