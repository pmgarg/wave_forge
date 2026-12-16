// Mirrors schemas/model.schema.json (v0.2) and the service responses. The schema is the
// authority; these types only describe what the editor reads and writes.

export type Scalar = "u8" | "u16" | "u32" | "u64" | "i8" | "i16" | "i32" | "i64" | "bool" | "f32" | "f64";
export type FieldType = Scalar | "bytes" | "array";
export type ComponentKind = "application" | "device" | "service";
export type TargetKind = "linux" | "rtos" | "fpga" | "baremetal";   // BAREMETAL: no OS, one superloop
export type LinkClass = "control" | "data" | "event";
export type Overflow = "return_full" | "drop_new" | "drop_oldest" | "keep_latest";
export type Qualification = "illustrative" | "experimental" | "qualified";

export interface Field { id: string; type: FieldType; max_bytes?: number; elem?: Scalar; count?: number }
export interface Message { id: string; version: string; description?: string; fields: Field[] }
export type InterfaceStyle = "push" | "request_reply" | "operations" | "stream";   // XCVR2 hook: stream
/** XCVR2 hook: sample types of a stream interface (complex 16-bit, 32-bit integer, 32-bit float). */
export const SAMPLE_TYPES = ["ci16", "ci32", "cf32"] as const;
export type SampleType = (typeof SAMPLE_TYPES)[number];
/** One operation of a request/reply or operations interface; `reply` is absent for a one-way command. */
export interface Operation { id: string; request: string; reply?: string }
/** push: one message one way. request_reply: one operation `call`. operations: several named operations.
 * stream (XCVR2 hook): sample blocks one way; the compiler generates the message `<id>Block`. */
export interface Interface {
  id: string; version: string; style: InterfaceStyle; message?: string; request?: string; reply?: string;
  operations?: Operation[]; description?: string;
  sample_type?: SampleType; block_samples?: number; rate_hz?: number;   // XCVR2 hook: style stream
}
export interface Port { id: string; direction: "uses" | "provides"; interface: string; optional?: boolean }
export type PropertyType = Scalar | "string" | "struct" | "sequence";
export type PropertyValue = number | boolean | string | PropertyValue[] | { [key: string]: PropertyValue };
export interface StructField { id: string; type: Scalar | "string"; default?: number | boolean | string; max_length?: number }
export const PROPERTY_KINDS = ["configure", "query", "allocation", "execparam", "factoryparam", "test", "event"] as const;
/** Scalars as before; string (max_length), struct (fields) and sequence (elem, max_count) are the SCA-oriented shapes. */
export interface Property {
  id: string; type: PropertyType; default?: PropertyValue; access: "readwrite" | "readonly"; description?: string;
  kinds?: string[]; units?: string; range?: { min?: number; max?: number };
  max_length?: number; fields?: StructField[]; elem?: Scalar; max_count?: number;
}
export interface Context { id: string; priority: number; stack_bytes: number; affinity?: number[]; blocking?: boolean }
export interface Timer { id: string; period_us: number; overrun: "skip" | "coalesce"; context: string }
export interface Handler { port: string; context: string }
export interface Implementation {
  id: string; target_kind: TargetKind; language: "c" | "cpp" | "sv";
  memory_profile: "STATIC_ONLY" | "NO_HEAP" | "INIT_ONLY" | "MANAGED";
  contexts?: Context[]; timers?: Timer[]; handlers?: Handler[];
  /** PMR hook (REQ-07): language cpp only. class: generated base class and a std::pmr arena (memory). */
  cpp_api?: CppApi; memory?: CppMemory;
}
export type CppApi = "hooks" | "class";
export interface CppMemory { pmr_bytes?: number; pmr_resource?: "pool" | "monotonic" }
export interface Component {
  id: string; kind: ComponentKind; description?: string;
  ports: Port[]; properties: Property[]; implementations: Implementation[];
  /** Where the definition was copied from in the library (name, version, content hash); see `wf library check`. */
  library?: LibraryRecord;
}
export interface LibraryRecord { name: string; version: string; hash: string }
export interface Instance { id: string; component: string; properties?: Record<string, PropertyValue> }
export interface Connection {
  id: string; from: string; to: string; class: LinkClass; queue_depth: number; overflow: Overflow; deadline_us?: number;
}
export interface Placement { instance: string; domain: string; implementation: string; process?: string }
export interface Binding { connection: string; transport: string; config?: Record<string, unknown> }
export interface Deployment { id: string; description?: string; board: string; placements: Placement[]; bindings: Binding[] }
export interface Model {
  schema_version: string; id: string; description?: string;
  standard: { name: "sca" | "native"; version?: string; profile?: "lightweight" | "medium" | "full" };
  messages: Message[]; interfaces: Interface[]; components: Component[];
  assembly: { instances: Instance[]; connections: Connection[] };
  deployments: Deployment[];
}

export type Positions = Record<string, { x: number; y: number }>;
export type LayoutMode = "free" | "lanes";
/** Sidecar file. `nodes` are free-layout positions; `lane_nodes` hold x and the offset inside the domain lane. */
export interface Layout { version: number; nodes: Positions; lane_nodes?: Positions; mode?: LayoutMode }

export interface Diagnostic { rule_id: string; severity: "error" | "warning" | "info"; path: string; message: string; hint: string }

export interface PackDomain { id: string; kind: TargetKind; os: string; cluster?: string; arch?: string; cores?: number; execution?: string }
export interface PackTransport {
  id: string; classes: LinkClass[]; qualification: Qualification; max_payload_bytes?: number | null;
  implementation?: string | null; scope?: string | null;
}
export interface PackSummary {
  id: string; valid: boolean; name?: string; description?: string; soc_family?: string;
  qualification?: Qualification; provenance?: string; domains?: PackDomain[];
  links?: { a: string; b: string; transports: PackTransport[] }[]; diagnostics?: Diagnostic[];
}
export interface LibraryEntry {
  file: string; title: string; summary: string; tags: string[];
  messages: Message[]; interfaces: Interface[]; component: Component;
}
export interface Session {
  model_path: string; model_name: string; model: Model | null; model_sha256: string | null;
  diagnostics: Diagnostic[]; layout: Layout; layout_path: string; packs: PackSummary[];
  library: LibraryEntry[]; library_errors: { file: string; message: string }[];
  backends: string[]; known_backends: string[]; capabilities: { build: boolean; run: boolean; test: boolean };
  missing?: boolean; agent: AgentStatus;
  warnings: { code: string; message: string; paths?: string[] }[]; tool_version: string; token: string;
}

export interface TransportOption extends PackTransport {
  selected: boolean; legal: boolean; reason: string; rule_ids: string[];
  notes: { rule_id: string; severity: string; message: string; hint: string }[];
}
export interface ConnectionTransports {
  connection: string; class: LinkClass; available: boolean; reason?: string; selected?: string | null;
  selected_reason?: string;
  link?: { from_domain: string; to_domain: string; scope: string };
  message?: { id: string; max_wire_bytes: number } | null;
  transports: TransportOption[];
}
export interface TransportsResponse {
  deployment: string; board?: string; source?: "compiler" | "pack_rules"; message?: string;
  connections: Record<string, ConnectionTransports>;
}

export interface SaveResponse {
  saved: boolean; layout_saved: boolean; conflict: boolean; diagnostics: Diagnostic[]; message?: string;
  model_sha256: string | null;
}
/** Reference user logic the service copied into the project because the component had no user code yet. */
export interface SeededLogic { component: string; source: string; files: string[]; dir?: string; error?: string }
export interface GenerateResponse {
  ok: boolean; deployment?: string; out?: string; user_dir?: string; diagnostics: Diagnostic[]; message?: string;
  conflict?: string; board_qualification?: Qualification; seeded?: SeededLogic[];
  summary?: { written: string[]; kept_user_files: string[]; removed: string[]; orphan_user_files: string[]; backends: string[] };
}
export interface JobResponse {
  available: boolean; message?: string; exit_code?: number | null; timed_out?: boolean; duration_s?: number;
  stdout_tail?: string; stderr_tail?: string; stdout_truncated?: boolean; stderr_truncated?: boolean;
  command?: string; deployment?: string; report?: unknown;
}

export interface Template {
  id: string; file: string; title: string; description: string;
  thumbnail: { domains: TargetKind[]; chain: string[] }; keywords: string[];
  counts: { components: number; instances: number; connections: number; deployments: number };
  deployments: { id: string; board: string }[]; model: Model;
}
export interface OutputState {
  deployment: string; out: string; user_dir: string; generated: boolean; stale: boolean; built: boolean;
}

/** One connection's counters in a run report (merged over both sides of the link). */
export interface ConnectionCounters { sent?: number; delivered?: number; full?: number; dropped?: number; deadline_miss?: number; errors?: number }
export interface RunSummary {
  ok: boolean;
  instances: Record<string, { component?: string; state?: string; properties?: Record<string, PropertyValue> }>;
  connections: Record<string, ConnectionCounters>;
}

export interface AgentStatus { enabled: boolean; provider: string | null; model: string | null }
export interface Finding {
  rule_id: string; severity: "error" | "warning" | "info"; subject: string; message: string; evidence?: string; suggestion?: string;
  fix?: { label: string; action: string; args: Record<string, unknown> } | null;
}
export interface ChecksResponse {
  deployment: string; findings: Finding[]; counts: Record<string, number>; notes: string[]; compiler: { error: number; warning: number; info: number };
}
export interface ProposalSummary { id: string; status: string; kind?: string; summary?: string; created?: string; caller?: string; stale?: boolean; new_errors?: number }
/** Rule A-CODE-11: user state that callbacks moved onto different contexts would share. */
export interface SharedState { rule_id: string; message: string; what?: string; state?: string; contexts?: Record<string, string[]>; lines?: string[] }
export interface Proposal extends ProposalSummary {
  diff: string;
  /** sha256 of the proposal content (WF-SEC-06): Apply approves exactly this content. */
  content_sha256?: string;
  /** Present when applying needs the person's explicit acknowledgement (`accept_shared_state`). */
  shared_state?: SharedState[]; needs_acknowledgement?: "shared_state"; warning?: string | null; operations?: { op: string; args: Record<string, unknown>; notes?: string[] }[];
  diagnostics_before?: Diagnostic[]; diagnostics_after?: Diagnostic[]; new_error_list?: Diagnostic[];
}
export interface AssistantReply {
  answer: string; mode: string; provider: string | null; note?: string; proposals: string[];
  usage?: Record<string, number>; budgets?: Record<string, number>; stopped?: string | null;
}
export interface FileEntry { path: string; size: number }
export interface FileContent { path: string; size: number; truncated: boolean; binary: boolean; content: string }

export type Selection =
  | { kind: "instance"; id: string }
  | { kind: "connection"; id: string }
  | null;

export const SCALARS: Scalar[] = ["u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "bool", "f32", "f64"];
export const FIELD_TYPES: FieldType[] = [...SCALARS, "bytes", "array"];
export const ID_PATTERN = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;
