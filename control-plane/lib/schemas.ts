// One runtime check per factory API response, built from lib/validate.ts. Each check names every
// field of its type in lib/types.ts, so the compiler fails if the two drift apart.
import type {
  AgentRoute, AgentRun, CredentialsResponse, LoginKind, ProviderLogin, AgentsResponse, Approval, AuditEvent, AuditEventDetail, AuditResponse, CheckCounts, ContextBoundary,
  DerivedRecord, FloorResponse, GateItem, GoalAsset, GoalDetail, GoalExploration, GraphEdge, GraphGoal, GraphNode,
  GraphResponse, Holder, Invocation, JournalEvent, LedgerEvent, Lens, LensCheck, PlannerRun, Proposal, ProposalNode,
  QueueResponse, RunLog, RunsResponse, Snapshot, TicketDetail, TicketSpec, TicketState, WorktreeStatus, WorktreesResponse,
} from './types';
import { any, arr, bool, either, lenient, lit, nullable, num, obj, optional, record, str, type Check } from './validate';

const strs = arr(str());
const state = str<TicketState>();
const command = arr(str());
const commands = <K extends string>(): Check<Partial<Record<K, string[]>>> => record(command) as Check<Partial<Record<K, string[]>>>;

export const gateItem = obj<GateItem>({
  key: str(), ticket: str(), subject: optional(str()), goal: optional(str()), state: str(), need: str(), detail: str(),
  command: nullable(str()), category: str(), priority: str(), title: nullable(str()), role: nullable(str()),
  risk: nullable(str()), head: nullable(str()), attempts: nullable(num()), updated: num(),
});

export const queueResponse = obj<QueueResponse>({ items: arr(gateItem) });

const ticketSpec = obj<TicketSpec>({
  id: str(), title: str(), description: str(), acceptance: strs, paths: strs, depends_on: strs, role: str(),
  spec: optional(record(any())),
});

const checkCounts = obj<CheckCounts>({
  status: str(), total: num(), passed: num(), failed: num(), skipped: num(),
  tests: optional(arr(obj<{ id: string; status: string }>({ id: str(), status: str() }))),
});

const lensCheck = obj<LensCheck>({ id: str(), counts: nullable(checkCounts), negative_control: nullable(checkCounts) });

const lens = obj<Lens>({
  verdict: nullable(str()), findings: arr(any()), reviewed_head: nullable(str()), checks: arr(lensCheck),
  // Checked by the controller only for a PASS lens; a failed review keeps what the reviewer wrote.
  acceptance_tests: lenient(nullable(arr(obj<{ acceptance: number; tests: { check: string; test: string }[] }>({
    acceptance: num(), tests: arr(obj<{ check: string; test: string }>({ check: str(), test: str() })),
  })))) as Check<Lens['acceptance_tests']>,
});

const approval = obj<Approval>({
  head: str(), risk_digest: str(), reviewer: str(), note: str(), at: num(), decided_by: optional(str<'policy'>()),
});

const ledgerEvent = obj<LedgerEvent>({ sequence: num(), state, at: num(), details: record(any()) });

const journalEvent = obj<JournalEvent>({
  at: num(), event: str(), action: optional(str()), ticket: optional(str()), returncode: optional(num()),
  detail: optional(nullable(str())), reason: optional(str()), round: optional(num()),
});

const contextBoundary = obj<ContextBoundary>({
  sequence: num(), action: str(), layer: str(), trigger: str(), before_tokens: num(), after_tokens: num(),
  items: arr(obj<ContextBoundary['items'][number]>({ id: str(), sha256: str(), source: nullable(str()) })),
  context_file: str(), context_sha256: str(), summary_file: nullable(str()), summary_sha256: nullable(str()),
  covers: optional(strs),
});

export const ticketDetail = obj<TicketDetail>({
  id: str(), state, ticket: ticketSpec, attempts: num(), head: nullable(str()), base: nullable(str()),
  branch: nullable(str()), worktree: nullable(str()), error: nullable(str()), pr_url: nullable(str()),
  hold_reason: nullable(str()), hold_version: num(),
  review: obj<TicketDetail['review']>({ verdict: nullable(str()), lenses: record(lens) }),
  risk: nullable(obj<NonNullable<TicketDetail['risk']>>({
    level: nullable(str()), requires_human: nullable(bool()), assessor_requested_human: nullable(bool()),
    rationale: nullable(str()), digest: nullable(str()),
  })),
  approval: nullable(approval),
  context: obj<TicketDetail['context']>({
    breaker: obj<TicketDetail['context']['breaker']>({ open: bool(), failures: num() }),
    boundaries: arr(contextBoundary),
  }),
  diff: obj<TicketDetail['diff']>({ files: strs, stat: str(), patch: str(), truncated: bool() }),
  logs: obj<TicketDetail['logs']>({
    directory: nullable(str()),
    files: arr(obj<{ name: string; bytes: number }>({ name: str(), bytes: num() })),
    tails: record(nullable(str())),
  }),
  events: arr(ledgerEvent), autopilot: arr(journalEvent), commands: commands(), not_instrumented: strs,
});

const goalAsset = obj<GoalAsset>({
  id: num(), goal_id: nullable(str()), ticket_id: str(), head_sha: str(), kind: str(), name: str(),
  path: nullable(str()), source: str(), status: str(), at: num(),
});

const goalExploration = obj<GoalExploration>({
  id: num(), goal_id: nullable(str()), ticket_id: str(), attempt: num(), head_sha: nullable(str()), outcome: str(),
  verdict: nullable(str()), fingerprint: str(), summary: str(), at: num(),
});

const derivedRecord: Check<DerivedRecord> = either(
  obj<Extract<DerivedRecord, { found: false }>>({ ref: str(), kind: nullable(str()), id: str(), found: lit(false), record: lit(null) }),
  obj<{ ref: string; kind: string; id: string; found: true; record: Record<string, unknown> }>({
    ref: str(), kind: str(), id: str(), found: lit(true), record: record(any()),
  }) as Check<DerivedRecord>,
  'a resolved or unknown record reference',
);

// Every field kept only if it has the right type: an INVALID proposal stores the planner's text.
const proposedTicket = obj<NonNullable<Proposal['ticket']>>({
  id: lenient(str()), title: lenient(str()), description: lenient(str()), acceptance: lenient(strs),
  paths: lenient(strs), depends_on: lenient(strs), role: lenient(str()), spec: lenient(record(any())),
  goal: lenient(str()), supersedes: lenient(strs),
});

const proposal = obj<Proposal>({
  id: str(), goal_id: str(), run: num(), state: str(),
  ticket: (v, p) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? proposedTicket(v, p) : null),
  rationale: str(), derived_from: arr(any()), reason: nullable(str()), decided_by: nullable(str()), note: nullable(str()),
  created: num(), decided: nullable(num()),
  supersedes: arr(obj<Proposal['supersedes'][number]>({ id: str(), title: nullable(str()), state, error: nullable(str()) })),
  derived: arr(derivedRecord), commands: commands(),
});

export const goalDetail = obj<GoalDetail>({
  id: str(),
  goal: obj<GoalDetail['goal']>({ id: str(), objective: str(), acceptance: strs, paths: strs }),
  state: str(), planner_runs: num(), last_digest: nullable(str()),
  tickets: arr(obj<GoalDetail['tickets'][number]>({ id: str(), title: nullable(str()), state, attempts: num() })),
  assets: arr(goalAsset), exploration: arr(goalExploration), proposals: arr(proposal), commands: commands(),
});

export const snapshot = obj<Snapshot>({
  coordinator_locked: bool(), recorded_at: num(),
  tickets: arr(obj<Snapshot['tickets'][number]>({ id: str(), state, title: str() })),
});

const holder = obj<Holder>({ kind: str(), key: str(), reason: str() });

const graphNode = obj<GraphNode>({
  id: str(), title: str(), role: nullable(str()), state, phase: str(), depends_on: strs, unmet: strs, attempts: num(),
  head: nullable(str()), risk: nullable(str()), verdicts: record(nullable(str())), held: bool(),
  hold_reason: nullable(str()), pr_url: nullable(str()), error: nullable(str()), updated: num(),
  holder: nullable(holder), agents: strs, needs_human: bool(), layer: num(), goal: nullable(str()),
});

const proposalNode = obj<ProposalNode>({
  id: str(), kind: str(), goal: str(), state: str(), title: nullable(str()), role: nullable(str()), depends_on: strs,
  rationale: str(), run: num(), created: num(), layer: num(),
});

const graphGoal = obj<GraphGoal>({
  id: str(), state: str(), objective: nullable(str()), planner_runs: num(), tickets: strs, proposals: strs,
});

const graphEdge = obj<GraphEdge>({ from: str(), to: str(), met: bool(), known: bool(), proposed: optional(bool()) });

export const graphResponse = obj<GraphResponse>({
  nodes: arr(graphNode), edges: arr(graphEdge), goals: arr(graphGoal), proposals: arr(proposalNode),
  configuration_loaded: bool(), not_instrumented: strs,
});

const optionalNum = nullable(num());

export const floorResponse = obj<FloorResponse>({
  now: num(), window_seconds: num() as Check<FloorResponse['window_seconds']>, bucket_seconds: num(),
  heartbeat: obj<FloorResponse['heartbeat']>({
    last_event_at: optionalNum, controller_active: bool(), autopilot_active: bool(),
    autopilot_last: nullable(obj<NonNullable<FloorResponse['heartbeat']['autopilot_last']>>({
      at: num(), event: str(), reason: optional(nullable(str())), rounds: optional(optionalNum),
      action: optional(nullable(str())), ticket: optional(nullable(str())),
    })),
  }),
  throughput: obj<FloorResponse['throughput']>({
    ready: num(), merged: num(), failed: num(), first_pass: num(), median_lead_seconds: optionalNum,
    lead_samples: num(), median_merge_wait_seconds: optionalNum, merge_samples: num(),
    median_human_wait_seconds: optionalNum, human_wait_samples: num(),
  }),
  waiting_on_human: obj<FloorResponse['waiting_on_human']>({ count: num(), oldest_seconds: optionalNum }),
  wip: record(num()), total_tickets: num(),
  series: arr(obj<FloorResponse['series'][number]>({ start: num(), passed: num(), to_human: num(), failed: num() })),
  recent: arr(obj<FloorResponse['recent'][number]>({
    sequence: num(), ticket: str(), title: nullable(str()), state, previous: nullable(state), at: num(),
  })),
  not_instrumented: strs,
});

const eventFields = {
  sequence: num(), ticket: str(), state, previous: nullable(state), at: num(), type: str(), actor: str(),
  summary: str(), details: record(any()),
};

const auditRow = obj<AuditEvent>({ ...eventFields, title: nullable(str()) });

/** `audit?sequence=N`: one event, without the title the list adds. */
export const auditEvent = obj<AuditEventDetail>(eventFields);

type Integrity = AuditResponse['integrity'];

export const auditResponse = obj<AuditResponse>({
  events: arr(auditRow), matched: num(), total: num(), next_before: nullable(num()),
  facets: obj<AuditResponse['facets']>({ type: record(num()), actor: record(num()), ticket: record(num()) }),
  integrity: obj<Integrity>({
    checks: arr(obj<Integrity['checks'][number]>({ id: str(), ok: bool(), pending: optional(bool()), detail: str() })),
    events: num(), high_water: num(), digest: str(), digest_through: num(), tamper_evident: bool(),
    chain: obj<Integrity['chain']>({ status: str(), sealed: num(), backfilled: num(), problems: strs }),
    note: str(),
  }),
});

const worktree = obj<WorktreeStatus>({
  ticket: str(), title: str(), state, path: str(), branch: nullable(str()), recorded_head: nullable(str()),
  worktree_head: nullable(str()), exists: bool(), registered: bool(), dirty_files: nullable(num()), status: str(),
});

const looseWorktree = { path: str(), branch: nullable(str()), head: nullable(str()) };

export const worktreesResponse = obj<WorktreesResponse>({
  worktrees: arr(worktree),
  earlier_attempts: arr(obj<WorktreesResponse['earlier_attempts'][number]>({ ...looseWorktree, ticket: str() })),
  orphans: arr(obj<WorktreesResponse['orphans'][number]>(looseWorktree)),
});

const plannerRun = obj<PlannerRun>({
  goal: str(), run: num(), at: num(), outcome: str(), error: nullable(str()), proposals: strs,
});

const agentRoute = obj<AgentRoute>({
  key: str(), kind: str(), provider: str(), model: nullable(str()), effort: nullable(str()), active: strs,
  assigned: strs, status: str(), runs: optional(arr(plannerRun)),
});

type Controller = AgentsResponse['controller'][number];

export const agentsResponse = obj<AgentsResponse>({
  agents: arr(agentRoute),
  controller: arr(obj<Controller>({
    key: str(), kind: str(), status: str(), detail: str(),
    last_event: optional(nullable(obj<NonNullable<Controller['last_event']>>({
      at: num(), event: str(), reason: optional(str()),
    }))),
  })),
  subagent_budget: num(), configuration_loaded: bool(), not_instrumented: strs,
});

const agentRun = obj<AgentRun>({
  id: str(), directory: str(), prefix: str(), ticket: str(), title: nullable(str()), current_attempt: bool(),
  role: str(), lens: nullable(str()), agent: str(), started: num(), finished: nullable(num()),
  seconds: nullable(num()), status: str(), verdict: nullable(str()), summary: nullable(str()), files: record(num()),
});

const invocation = obj<Invocation>({
  invocation: str(), command: str(), preview: bool(), started: optional(num()), finished: optional(num()),
  seconds: optional(num()), exit_code: optional(num()), outcome: str(),
});

export const runsResponse = obj<RunsResponse>({
  runs: arr(agentRun), invocations: arr(invocation), not_instrumented: strs, timing_source: str(),
});

export const runLog = obj<RunLog>({
  directory: str(), prefix: str(), kind: str(), bytes: num(), truncated: bool(), modified: num(), text: str(),
});

const loginKind = obj<LoginKind>({ kind: str(), variable: str(), label: str() });

const providerLogin = obj<ProviderLogin>({
  provider: str(), kinds: arr(loginKind),
  saved: nullable(obj<NonNullable<ProviderLogin['saved']>>({ kind: str(), variable: str(), saved_at: nullable(str()) })),
  environment: strs,
});

export const credentialsResponse = obj<CredentialsResponse>({ file: str(), problem: nullable(str()), providers: arr(providerLogin) });
