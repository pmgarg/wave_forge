// Pure edit operations on a model draft. Every user action is one transaction built from
// these. They keep references consistent (rename and delete cascades) and choose defaults;
// they do not judge whether the result is valid: that is the service's job.
import type { Component, Connection, CppApi, CppMemory, Deployment, Implementation, Instance, Interface, LibraryEntry, Model, Operation, PackSummary, Placement, Port, Positions, SampleType, Scalar, TargetKind } from "./types";

/** BAREMETAL: targets with small static stacks and RTOS-scale priorities (an RTOS, or bare metal without an OS). */
export const smallTarget = (kind: string): boolean => kind === "rtos" || kind === "baremetal";

export const INT_RANGES: Record<string, [number, number]> = {
  u8: [0, 255], u16: [0, 65535], u32: [0, 4294967295], u64: [0, Number.MAX_SAFE_INTEGER],
  i8: [-128, 127], i16: [-32768, 32767], i32: [-2147483648, 2147483647],
  i64: [Number.MIN_SAFE_INTEGER, Number.MAX_SAFE_INTEGER],
};

/** Form-level check of a property value: type and range of the declared scalar type. */
export function checkScalar(type: Scalar, text: string): { ok: true; value: number } | { ok: false; error: string } {
  const trimmed = text.trim();
  if (trimmed === "" || !/^[-+]?(\d+\.?\d*([eE][-+]?\d+)?|\.\d+([eE][-+]?\d+)?)$/.test(trimmed)) {
    return { ok: false, error: "not a number" };
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) return { ok: false, error: "not a finite number" };
  if (type === "f32" || type === "f64") return { ok: true, value };
  if (!Number.isInteger(value)) return { ok: false, error: `${type} takes whole numbers` };
  const [lo, hi] = INT_RANGES[type];
  if (value < lo || value > hi) {
    const wide = type === "u64" || type === "i64";
    return { ok: false, error: wide ? `the editor handles ${type} values up to 2^53 - 1` : `outside ${type} range ${lo}..${hi}` };
  }
  return { ok: true, value };
}

export function uniqueId(base: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  const stem = base.slice(0, 56);
  if (!used.has(stem)) return stem;
  for (let n = 2; ; n += 1) {
    const candidate = `${stem}_${n}`;
    if (!used.has(candidate)) return candidate;
  }
}

export function snakeCase(id: string): string {
  return id.replace(/([a-z0-9])([A-Z])/g, "$1_$2").replace(/([A-Z]+)([A-Z][a-z])/g, "$1_$2").toLowerCase();
}

export const endpoint = (ref: string): [string, string] => {
  const dot = ref.indexOf(".");
  return [ref.slice(0, dot), ref.slice(dot + 1)];
};

export function componentOf(model: Model, instanceId: string): Component | undefined {
  const inst = model.assembly.instances.find((i) => i.id === instanceId);
  return inst ? model.components.find((c) => c.id === inst.component) : undefined;
}

export function portOf(model: Model, ref: string): Port | undefined {
  const [inst, port] = endpoint(ref);
  return componentOf(model, inst)?.ports.find((p) => p.id === port);
}

/** The operations of a request/reply or operations interface (a request/reply interface has one, `call`). */
export function operationsOf(iface: Interface | undefined): Operation[] {
  if (!iface) return [];
  if (iface.style === "request_reply") return [{ id: "call", request: iface.request ?? "", ...(iface.reply ? { reply: iface.reply } : {}) }];
  if (iface.style === "operations") return iface.operations ?? [];
  return [];
}

/** What travels over an interface, in a few words: the message, or request and reply, or the operations. */
export function interfaceLabel(iface: Interface | undefined): string {
  if (!iface) return "";
  if (iface.style === "request_reply") return `${iface.request ?? "?"} \u21c4 ${iface.reply ?? "?"}`;
  if (iface.style === "operations") {
    const ops = iface.operations ?? [];
    return ops.length === 1 ? `${ops[0].id}()` : `${ops.length} operations`;
  }
  if (iface.style === "stream") return streamLabel(iface);   // XCVR2 hook
  return iface.message ?? "";
}

/** Longer form for tooltips: every operation with its request and reply. */
export function interfaceDetail(iface: Interface | undefined): string {
  if (!iface) return "";
  if (iface.style === "push" || !iface.style) return `push of ${iface.message ?? "?"}`;
  if (iface.style === "stream") return streamDetail(iface);   // XCVR2 hook
  return operationsOf(iface).map((op) => `${op.id}: ${op.request}${op.reply ? ` \u2192 reply ${op.reply}` : " (no reply)"}`).join("; ");
}

export function interfaceMessages(iface: Interface): string[] {
  if (iface.style === "push" || !iface.style) return iface.message ? [iface.message] : [];
  return operationsOf(iface).flatMap((op) => [op.request, ...(op.reply ? [op.reply] : [])]);
}

/**
 * The handlers a software implementation needs for one port. Request/reply and operations interfaces are
 * lowered by the compiler to pushes, and handlers are written for the lowered port ids: `<port>_<op>` on the
 * serving (provides) side, `<port>_<op>_reply` on the calling (uses) side when the operation has a reply.
 */
export function handlerIdsOfPort(interfaces: Interface[], port: Port): { id: string; note: string }[] {
  const iface = interfaces.find((i) => i.id === port.interface);
  if (!iface || iface.style === "push" || !iface.style || iface.style === "stream") {   // XCVR2 hook: a stream is one-way, like push
    const note = iface?.style === "stream" ? streamBlockId(iface) : iface?.message ?? "";
    return port.direction === "provides" ? [{ id: port.id, note }] : [];
  }
  return operationsOf(iface).flatMap((op) => (port.direction === "provides"
    ? [{ id: `${port.id}_${op.id}`, note: `request ${op.request}` }]
    : op.reply ? [{ id: `${port.id}_${op.id}_reply`, note: `reply ${op.reply}` }] : []));
}

export function handlerPorts(interfaces: Interface[], comp: Component): { id: string; note: string }[] {
  return comp.ports.flatMap((port) => handlerIdsOfPort(interfaces, port));
}

/**
 * Edit an interface and keep the handlers of every component that uses it in step: the handler ids of a
 * request/reply or operations port depend on the style and the operation ids. `renamed` maps old operation
 * ids to new ones so a renamed operation keeps the context its handler ran in; a handler that no longer
 * exists is dropped and a new one runs in the implementation's first context.
 */
export function editInterface(model: Model, ifaceId: string, fn: (iface: Interface) => void, renamed: Record<string, string> = {}): void {
  const iface = model.interfaces.find((i) => i.id === ifaceId);
  if (!iface) return;
  const users = model.components.flatMap((comp) => comp.ports.filter((p) => p.interface === ifaceId).map((port) => ({ comp, port })));
  const before = users.map(({ port }) => handlerIdsOfPort(model.interfaces, port).map((h) => h.id));
  fn(iface);
  users.forEach(({ comp, port }, index) => {
    const after = handlerIdsOfPort(model.interfaces, port).map((h) => h.id);
    const carried = (old: string): string => {
      for (const [from, to] of Object.entries(renamed)) {
        if (old === `${port.id}_${from}`) return `${port.id}_${to}`;
        if (old === `${port.id}_${from}_reply`) return `${port.id}_${to}_reply`;
      }
      return old;
    };
    for (const impl of comp.implementations) {
      if (impl.target_kind === "fpga" || !impl.handlers) continue;
      const contexts = new Map<string, string>();
      impl.handlers = impl.handlers.filter((h) => {
        if (!before[index].includes(h.port)) return true;
        contexts.set(carried(h.port), h.context);
        return false;
      });
      for (const id of after) {
        const context = contexts.get(id) ?? impl.contexts?.[0]?.id;
        if (context !== undefined) impl.handlers.push({ port: id, context });
      }
    }
  });
}

/** The interfaces that carry a message, as request, reply or pushed message. */
export function interfacesUsingMessage(model: Model, messageId: string): Interface[] {
  return model.interfaces.filter((i) => interfaceMessages(i).includes(messageId));
}

export function messageOfConnection(model: Model, conn: Connection): string | undefined {
  const port = portOf(model, conn.from);
  return port ? interfaceLabel(model.interfaces.find((i) => i.id === port.interface)) || undefined : undefined;
}

export function interfaceOfConnection(model: Model, conn: Connection): Interface | undefined {
  const port = portOf(model, conn.from);
  return port ? model.interfaces.find((i) => i.id === port.interface) : undefined;
}

export function packOf(packs: PackSummary[], dep: Deployment | undefined): PackSummary | undefined {
  return dep ? packs.find((p) => p.id === dep.board && p.valid) : undefined;
}

/** A default placement: the first board domain for which the component has an implementation. */
export function defaultPlacement(comp: Component | undefined, pack: PackSummary | undefined, instance: string): Placement | null {
  if (!comp || !pack?.domains) return null;
  for (const domain of pack.domains) {
    const impl = comp.implementations.find((i) => i.target_kind === domain.kind);
    if (impl) return { instance, domain: domain.id, implementation: impl.id };
  }
  return null;
}

export function addInstance(model: Model, componentId: string, packs: PackSummary[]): string {
  const id = uniqueId(snakeCase(componentId), model.assembly.instances.map((i) => i.id));
  model.assembly.instances.push({ id, component: componentId });
  const comp = model.components.find((c) => c.id === componentId);
  for (const dep of model.deployments) {
    const placement = defaultPlacement(comp, packOf(packs, dep), id);
    if (placement) dep.placements.push(placement);
  }
  return id;
}

export function removeConnection(model: Model, id: string): void {
  model.assembly.connections = model.assembly.connections.filter((c) => c.id !== id);
  for (const dep of model.deployments) dep.bindings = dep.bindings.filter((b) => b.connection !== id);
}

export function removeInstance(model: Model, id: string): void {
  const doomed = model.assembly.connections.filter((c) => endpoint(c.from)[0] === id || endpoint(c.to)[0] === id);
  for (const conn of doomed) removeConnection(model, conn.id);
  model.assembly.instances = model.assembly.instances.filter((i) => i.id !== id);
  for (const dep of model.deployments) dep.placements = dep.placements.filter((p) => p.instance !== id);
}

export function renameInstance(model: Model, oldId: string, newId: string): void {
  for (const inst of model.assembly.instances) if (inst.id === oldId) inst.id = newId;
  for (const conn of model.assembly.connections) {
    for (const side of ["from", "to"] as const) {
      const [inst, port] = endpoint(conn[side]);
      if (inst === oldId) conn[side] = `${newId}.${port}`;
    }
  }
  for (const dep of model.deployments) for (const p of dep.placements) if (p.instance === oldId) p.instance = newId;
}

export function renameConnection(model: Model, oldId: string, newId: string): void {
  for (const conn of model.assembly.connections) if (conn.id === oldId) conn.id = newId;
  for (const dep of model.deployments) for (const b of dep.bindings) if (b.connection === oldId) b.connection = newId;
}

export function addConnection(model: Model, from: string, to: string): string {
  const [fromInst] = endpoint(from);
  const [toInst] = endpoint(to);
  const id = uniqueId(`c_${fromInst}_${toInst}`, model.assembly.connections.map((c) => c.id));
  model.assembly.connections.push({ id, from, to, class: "data", queue_depth: 16, overflow: "return_full" });
  return id;
}

/** Why the canvas does not draw a link from a uses port to a provides port, or null when it may. */
export function connectProblem(model: Model, from: string, to: string): string | null {
  const a = portOf(model, from);
  const b = portOf(model, to);
  if (!a || !b) return "one end is not a port";
  if (a.direction !== "uses" || b.direction !== "provides") {
    return a.direction === b.direction
      ? `both ports are '${a.direction}' ports; a link goes from a uses port to a provides port`
      : "a link goes from a uses port (right side) to a provides port (left side)";
  }
  if (a.interface !== b.interface) return `interfaces differ: ${from} uses ${a.interface}, ${to} provides ${b.interface}`;
  if (model.assembly.connections.some((c) => c.from === from)) return `${from} is already connected; a uses port has one link`;
  return null;
}

/** What the canvas lets the user draw; the service still validates the result. */
export function canConnect(model: Model, from: string, to: string): boolean {
  return connectProblem(model, from, to) === null;
}

export function renameMessage(model: Model, oldId: string, newId: string): void {
  for (const msg of model.messages) if (msg.id === oldId) msg.id = newId;
  for (const iface of model.interfaces) {
    if (iface.message === oldId) iface.message = newId;
    if (iface.request === oldId) iface.request = newId;
    if (iface.reply === oldId) iface.reply = newId;
    for (const op of iface.operations ?? []) {
      if (op.request === oldId) op.request = newId;
      if (op.reply === oldId) op.reply = newId;
    }
  }
}

export function renameInterface(model: Model, oldId: string, newId: string): void {
  for (const iface of model.interfaces) if (iface.id === oldId) iface.id = newId;
  for (const comp of model.components) for (const port of comp.ports) if (port.interface === oldId) port.interface = newId;
}

export interface ComponentRenames { ports: Record<string, string>; implementations: Record<string, string> }

/** Insert or replace a component definition and carry renames into everything that refers to it. */
export function upsertComponent(model: Model, originalId: string | null, comp: Component, renames: ComponentRenames): void {
  const index = originalId === null ? -1 : model.components.findIndex((c) => c.id === originalId);
  if (index < 0) {
    model.components.push(comp);
    return;
  }
  model.components[index] = comp;
  const instances = new Set<string>();
  for (const inst of model.assembly.instances) {
    if (inst.component !== originalId) continue;
    inst.component = comp.id;
    instances.add(inst.id);
    if (inst.properties) {
      // Overrides of properties that no longer exist would only produce errors; drop them.
      const known = new Set(comp.properties.filter((p) => p.access === "readwrite").map((p) => p.id));
      for (const key of Object.keys(inst.properties)) if (!known.has(key)) delete inst.properties[key];
      if (Object.keys(inst.properties).length === 0) delete inst.properties;
    }
  }
  const portIds = new Set(comp.ports.map((p) => p.id));
  const doomed: string[] = [];
  for (const conn of model.assembly.connections) {
    for (const side of ["from", "to"] as const) {
      const [inst, port] = endpoint(conn[side]);
      if (!instances.has(inst)) continue;
      const renamed = renames.ports[port] ?? port;
      if (!portIds.has(renamed)) doomed.push(conn.id);
      else if (renamed !== port) conn[side] = `${inst}.${renamed}`;
    }
  }
  for (const id of doomed) removeConnection(model, id);
  for (const dep of model.deployments) {
    for (const p of dep.placements) {
      if (instances.has(p.instance) && renames.implementations[p.implementation]) {
        p.implementation = renames.implementations[p.implementation];
      }
    }
  }
}

export function componentInUse(model: Model, id: string): boolean {
  return model.assembly.instances.some((i) => i.component === id);
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Merge a library fragment: messages, interfaces and the component are added when absent. */
export function mergeLibrary(model: Model, entry: LibraryEntry): { componentId: string; conflicts: string[] } {
  const conflicts: string[] = [];
  for (const msg of entry.messages) {
    const existing = model.messages.find((m) => m.id === msg.id);
    if (!existing) model.messages.push(structuredClone(msg));
    else if (!same(existing.fields, msg.fields)) conflicts.push(`message '${msg.id}' already exists with different fields; the model's definition is kept`);
  }
  for (const iface of entry.interfaces) {
    const existing = model.interfaces.find((i) => i.id === iface.id);
    if (!existing) model.interfaces.push(structuredClone(iface));
    else if (!same({ ...existing, description: undefined }, { ...iface, description: undefined })) conflicts.push(`interface '${iface.id}' already exists with a different definition (${interfaceLabel(existing)}); the model's definition is kept`);
  }
  const existing = model.components.find((c) => c.id === entry.component.id);
  if (!existing) model.components.push(structuredClone(entry.component));
  // The library record (name, version, hash) is provenance, not part of the definition.
  else if (!same({ ...existing, library: undefined }, { ...entry.component, library: undefined })) conflicts.push(`component '${entry.component.id}' already exists in the model; the model's definition is used`);
  return { componentId: entry.component.id, conflicts };
}

export function newDeployment(model: Model, id: string, board: string, packs: PackSummary[]): Deployment {
  const dep: Deployment = { id, board, placements: [], bindings: [] };
  const pack = packs.find((p) => p.id === board && p.valid);
  for (const inst of model.assembly.instances) {
    const placement = defaultPlacement(model.components.find((c) => c.id === inst.component), pack, inst.id);
    if (placement) dep.placements.push(placement);
  }
  return dep;
}

/** Re-target a deployment to another board: keep what still exists there, re-place the rest. */
export function setBoard(model: Model, dep: Deployment, board: string, packs: PackSummary[]): void {
  dep.board = board;
  const pack = packs.find((p) => p.id === board && p.valid);
  if (!pack?.domains) return;
  const domains = new Map(pack.domains.map((d) => [d.id, d]));
  dep.placements = dep.placements.flatMap((p) => {
    const comp = componentOf(model, p.instance);
    const domain = domains.get(p.domain);
    if (domain && comp?.implementations.some((i) => i.id === p.implementation && i.target_kind === domain.kind)) return [p];
    const fallback = defaultPlacement(comp, pack, p.instance);
    return fallback ? [fallback] : [p];
  });
}

export function implementationsFor(comp: Component | undefined, kind: TargetKind | undefined) {
  if (!comp) return [];
  return kind ? comp.implementations.filter((i) => i.target_kind === kind) : comp.implementations;
}

/** Layered left-to-right layout used when the sidecar has no position for a node. */
export function autoLayout(instances: Instance[], connections: Connection[], known: Record<string, { x: number; y: number }>) {
  const ids = instances.map((i) => i.id);
  const out = new Map<string, string[]>();
  for (const conn of connections) {
    const a = endpoint(conn.from)[0];
    const b = endpoint(conn.to)[0];
    if (a !== b) out.set(a, [...(out.get(a) ?? []), b]);
  }
  const rank = new Map<string, number>();
  const visiting = new Set<string>();
  const visit = (id: string, depth: number) => {
    if (visiting.has(id)) return;                    // a back edge: it does not push anything right
    if ((rank.get(id) ?? -1) >= depth) return;
    rank.set(id, depth);
    visiting.add(id);
    for (const next of out.get(id) ?? []) if (ids.includes(next)) visit(next, depth + 1);
    visiting.delete(id);
  };
  for (const id of ids) if (!rank.has(id)) visit(id, 0);
  const perRank = new Map<number, number>();
  const positions: Record<string, { x: number; y: number }> = {};
  for (const id of ids) {
    if (known[id]) {
      positions[id] = known[id];
      continue;
    }
    const r = rank.get(id) ?? 0;
    const row = perRank.get(r) ?? 0;
    perRank.set(r, row + 1);
    positions[id] = { x: 40 + r * NODE_PITCH_X, y: 60 + row * 270 + (row === 0 && spanned(rank, connections, r) ? SKIP_DROP_Y : 0) };
  }
  return positions;
}

/** How far a block is lowered when a link from an earlier to a later rank would otherwise run through it. */
const SKIP_DROP_Y = 200;

/** True when a forward link skips over rank `r` (for example a controller wired to both ends of a chain). */
function spanned(rank: Map<string, number>, connections: Connection[], r: number): boolean {
  return connections.some((conn) => {
    const a = rank.get(endpoint(conn.from)[0]);
    const b = rank.get(endpoint(conn.to)[0]);
    return a !== undefined && b !== undefined && Math.min(a, b) < r && r < Math.max(a, b);
  });
}

// --- fast architecture editing -----------------------------------------------------------

/**
 * Add an implementation for a target kind the component does not have yet. Software kinds copy
 * contexts, timers and handlers from an existing software implementation; FPGA gets an sv entry.
 */
export function addImplementation(comp: Component, kind: TargetKind, interfaces: Interface[] = []): Implementation {
  const ids = comp.implementations.map((i) => i.id);
  if (kind === "fpga") {
    const impl: Implementation = { id: uniqueId("fpga_sv", ids), target_kind: "fpga", language: "sv", memory_profile: "STATIC_ONLY" };
    comp.implementations.push(impl);
    return impl;
  }
  const donor = comp.implementations.find((i) => i.target_kind !== "fpga");
  const receiving = handlerPorts(interfaces, comp);
  const impl: Implementation = donor
    ? { ...structuredClone(donor), id: uniqueId(`${kind}_${donor.language === "cpp" ? "cpp" : "c"}`, ids), target_kind: kind }
    : {
      id: uniqueId(`${kind}_c`, ids), target_kind: kind, language: "c", memory_profile: "NO_HEAP",
      contexts: [{ id: "main", priority: smallTarget(kind) ? 5 : 40, stack_bytes: smallTarget(kind) ? 4096 : 65536 }],
      timers: [], handlers: receiving.map((p) => ({ port: p.id, context: "main" })),
    };
  if (donor && smallTarget(donor.target_kind) !== smallTarget(kind)) {
    // Stack sizes and priorities follow the usual scale of the target (small stacks and 1..7 on the RTOS
    // and on bare metal).
    for (const ctx of impl.contexts ?? []) {
      ctx.stack_bytes = smallTarget(kind) ? Math.min(ctx.stack_bytes, 8192) : Math.max(ctx.stack_bytes, 65536);
      ctx.priority = smallTarget(kind) ? Math.max(1, Math.min(7, Math.round(ctx.priority / 10))) : Math.min(90, ctx.priority * 10);
      delete ctx.affinity;
    }
  }
  if (donor && donor.target_kind !== kind) {
    if (kind === "baremetal") for (const ctx of impl.contexts ?? []) { delete ctx.affinity; delete ctx.blocking; }   // BAREMETAL: one core
    if (impl.memory_profile === "MANAGED" || (smallTarget(kind) && impl.memory_profile === "INIT_ONLY")) impl.memory_profile = "NO_HEAP";
  }
  comp.implementations.push(impl);
  return impl;
}

// --- PMR hook (REQ-07): C++ API and pmr arena of a language cpp implementation ------------

/** Bounds and default of memory.pmr_bytes, as in schemas/model.schema.json and the generator. */
export const PMR_BYTES_MIN = 256;
export const PMR_BYTES_MAX = 268435456;
export const PMR_DEFAULT_BYTES = 16384;

/** Form-level check of a pmr arena size: a whole number of bytes within the schema's range. */
export function checkPmrBytes(text: string): { ok: true; value: number } | { ok: false; error: string } {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return { ok: false, error: "a whole number of bytes" };
  const value = Number(trimmed);
  if (value < PMR_BYTES_MIN || value > PMR_BYTES_MAX) return { ok: false, error: `${PMR_BYTES_MIN}..${PMR_BYTES_MAX} bytes` };
  return { ok: true, value };
}

/** Change the language; cpp_api and memory exist for language cpp only (E-EXEC-07), so they go with it. */
export function setImplementationLanguage(impl: Implementation, language: Implementation["language"]): void {
  impl.language = language;
  if (language !== "cpp") {
    delete impl.cpp_api;
    delete impl.memory;
  }
}

/** Choose the C++ API. hooks is the default and has no arena: the key and memory are removed. */
export function setCppApi(impl: Implementation, api: CppApi): void {
  if (api === "class") {
    impl.cpp_api = "class";
  } else {
    delete impl.cpp_api;
    delete impl.memory;
  }
}

/** Set or remove (undefined) one memory setting; an empty memory is removed (the defaults apply). */
export function setCppMemory<K extends keyof CppMemory>(impl: Implementation, key: K, value: CppMemory[K] | undefined): void {
  const memory: CppMemory = { ...(impl.memory ?? {}) };
  if (value === undefined) delete memory[key]; else memory[key] = value;
  if (Object.keys(memory).length > 0) impl.memory = memory; else delete impl.memory;
}

/** What the compiler will say about cpp_api and memory (E-EXEC-07 and the schema), checked in the form. */
export function checkCppMemory(impl: Implementation): string[] {
  const problems: string[] = [];
  const cpp = impl.cpp_api !== undefined || impl.memory !== undefined;
  if (cpp && impl.language !== "cpp") {
    problems.push(`cpp_api and memory apply to language 'cpp' implementations only (this one is '${impl.language}'): set the language to C++ or remove them`);
    return problems;
  }
  if (impl.cpp_api !== undefined && impl.cpp_api !== "hooks" && impl.cpp_api !== "class") problems.push(`cpp_api '${String(impl.cpp_api)}' is not hooks or class`);
  else if (impl.memory !== undefined && (impl.cpp_api ?? "hooks") !== "class") problems.push("memory (the pmr arena) applies to the C++ API 'class' only: choose class, or remove the arena settings");
  const bytes = impl.memory?.pmr_bytes;
  if (bytes !== undefined && !checkPmrBytes(String(bytes)).ok) problems.push(`pmr arena of ${bytes} bytes: the size must be a whole number of ${PMR_BYTES_MIN}..${PMR_BYTES_MAX} bytes`);
  const resource = impl.memory?.pmr_resource;
  if (resource !== undefined && resource !== "pool" && resource !== "monotonic") problems.push(`pmr resource '${String(resource)}' is not pool or monotonic`);
  return problems;
}

/** Put an instance on a domain of one deployment. Returns the target kind when the component has no implementation for it. */
export function placeOnDomain(model: Model, depId: string, instanceId: string, domainId: string, packs: PackSummary[]): { ok: boolean; missing?: TargetKind } {
  const dep = model.deployments.find((d) => d.id === depId);
  const domain = packOf(packs, dep)?.domains?.find((d) => d.id === domainId);
  const comp = componentOf(model, instanceId);
  if (!dep || !domain || !comp) return { ok: false };
  const current = dep.placements.find((p) => p.instance === instanceId);
  const keep = current && comp.implementations.find((i) => i.id === current.implementation && i.target_kind === domain.kind);
  const impl = keep ?? comp.implementations.find((i) => i.target_kind === domain.kind);
  if (!impl) return { ok: false, missing: domain.kind };
  if (current) {
    if (current.domain !== domainId) delete current.process;
    current.domain = domainId;
    current.implementation = impl.id;
  } else {
    dep.placements.push({ instance: instanceId, domain: domainId, implementation: impl.id });
  }
  return { ok: true };
}

export interface Clip { instances: Instance[]; connections: Connection[]; placements: Record<string, Placement[]>; bindings: Record<string, { connection: string; transport: string }[]> }

/** The selected instances with the links among them, as a value that can be pasted later. */
export function copyInstances(model: Model, ids: string[]): Clip {
  const set = new Set(ids);
  const connections = model.assembly.connections.filter((c) => set.has(endpoint(c.from)[0]) && set.has(endpoint(c.to)[0]));
  const conns = new Set(connections.map((c) => c.id));
  return structuredClone({
    instances: model.assembly.instances.filter((i) => set.has(i.id)),
    connections,
    placements: Object.fromEntries(model.deployments.map((d) => [d.id, d.placements.filter((p) => set.has(p.instance))])),
    bindings: Object.fromEntries(model.deployments.map((d) => [d.id, d.bindings.filter((b) => conns.has(b.connection)).map((b) => ({ connection: b.connection, transport: b.transport }))])),
  });
}

/** Paste a clip: new instance and connection ids, same components, placements and transports. Returns old id -> new id. */
export function pasteInstances(model: Model, clip: Clip, packs: PackSummary[]): Record<string, string> {
  const renamed: Record<string, string> = {};
  for (const inst of clip.instances) {
    const comp = model.components.find((c) => c.id === inst.component);
    if (!comp) continue;
    const id = uniqueId(inst.id.replace(/_\d+$/, ""), model.assembly.instances.map((i) => i.id));
    renamed[inst.id] = id;
    model.assembly.instances.push({ ...structuredClone(inst), id });
    for (const dep of model.deployments) {
      const original = clip.placements[dep.id]?.find((p) => p.instance === inst.id);
      const domain = packOf(packs, dep)?.domains?.find((d) => d.id === original?.domain);
      const valid = original && domain && comp.implementations.some((i) => i.id === original.implementation && i.target_kind === domain.kind);
      const placement = valid ? { ...original, instance: id } : defaultPlacement(comp, packOf(packs, dep), id);
      if (placement) dep.placements.push(placement);
    }
  }
  for (const conn of clip.connections) {
    const [a, ap] = endpoint(conn.from);
    const [b, bp] = endpoint(conn.to);
    if (!renamed[a] || !renamed[b]) continue;
    const id = uniqueId(`c_${renamed[a]}_${renamed[b]}`, model.assembly.connections.map((c) => c.id));
    model.assembly.connections.push({ ...structuredClone(conn), id, from: `${renamed[a]}.${ap}`, to: `${renamed[b]}.${bp}` });
    for (const dep of model.deployments) {
      const binding = clip.bindings[dep.id]?.find((x) => x.connection === conn.id);
      if (binding) dep.bindings.push({ connection: id, transport: binding.transport });
    }
  }
  return renamed;
}

/**
 * Merge another model (a template) into this one: definitions are added when absent, instances and
 * connections get fresh ids, and each instance is placed by default in every deployment of this model.
 */
export function insertModel(model: Model, other: Model, packs: PackSummary[]): { instances: Record<string, string>; connections: string[]; conflicts: string[] } {
  const conflicts: string[] = [];
  for (const comp of other.components) {
    const entry: LibraryEntry = {
      file: "", title: comp.id, summary: "", tags: [], component: comp,
      messages: other.messages, interfaces: other.interfaces.filter((i) => comp.ports.some((p) => p.interface === i.id)),
    };
    entry.messages = other.messages.filter((m) => entry.interfaces.some((i) => interfaceMessages(i).includes(m.id)));
    conflicts.push(...mergeLibrary(model, entry).conflicts);
  }
  const clip: Clip = { instances: other.assembly.instances, connections: other.assembly.connections, placements: {}, bindings: {} };
  const before = new Set(model.assembly.connections.map((c) => c.id));
  const instances = pasteInstances(model, clip, packs);
  return { instances, connections: model.assembly.connections.filter((c) => !before.has(c.id)).map((c) => c.id), conflicts: [...new Set(conflicts)] };
}

export interface PortChoice { source: "model" | "library"; componentId: string; kind: Component["kind"]; portId: string; targets: TargetKind[] }

/** Components (in the model or the library) that have a port able to take the other end of a link from `port`. */
export function compatibleComponents(model: Model, library: LibraryEntry[], port: Port): PortChoice[] {
  const wanted = port.direction === "uses" ? "provides" : "uses";
  const choices: PortChoice[] = [];
  const scan = (comp: Component, source: "model" | "library") => {
    for (const other of comp.ports) {
      if (other.direction === wanted && other.interface === port.interface) {
        choices.push({ source, componentId: comp.id, kind: comp.kind, portId: other.id, targets: [...new Set(comp.implementations.map((i) => i.target_kind))] });
      }
    }
  };
  for (const comp of model.components) scan(comp, "model");
  for (const entry of library) if (!model.components.some((c) => c.id === entry.component.id)) scan(entry.component, "library");
  return choices;
}

/** Lane geometry: label strip, then nodes; an empty lane is a short drop target. */
export const LANE_PAD = 40;
export const LANE_EMPTY = 104;
export const LANE_GAP = 12;
export const LANE_SLOT = 196;

/** Height a node takes on the canvas, from its port rows (close enough to lay lanes out before measuring). */
export function estimateNodeHeight(component: Component | undefined, withResults = false): number {
  const provides = component?.ports.filter((p) => p.direction === "provides").length ?? 0;
  const uses = component?.ports.filter((p) => p.direction === "uses").length ?? 0;
  const rows = Math.max(provides, uses);
  return 62 + (rows > 0 ? rows * 36 + 7 : 34) + 27 + (withResults ? 26 : 0);
}
export const NODE_PITCH_X = 440;

/** Left-to-right ranks by link direction (back edges do not push anything right). */
export function ranksOf(instances: Instance[], connections: Connection[]): Map<string, number> {
  const ids = instances.map((i) => i.id);
  const out = new Map<string, string[]>();
  for (const conn of connections) {
    const a = endpoint(conn.from)[0];
    const b = endpoint(conn.to)[0];
    if (a !== b) out.set(a, [...(out.get(a) ?? []), b]);
  }
  const rank = new Map<string, number>();
  const visiting = new Set<string>();
  const visit = (id: string, depth: number) => {
    if (visiting.has(id) || (rank.get(id) ?? -1) >= depth) return;
    rank.set(id, depth);
    visiting.add(id);
    for (const next of out.get(id) ?? []) if (ids.includes(next)) visit(next, depth + 1);
    visiting.delete(id);
  };
  const hasInput = new Set(connections.map((c) => endpoint(c.to)[0]));
  for (const id of ids) if (!hasInput.has(id)) visit(id, 0);
  for (const id of ids) if (!rank.has(id)) visit(id, 0);
  return rank;
}

/**
 * Layered layout of every node (the Auto-layout button); `heights` lets tall nodes take more room.
 * Each group of connected blocks is one band: ranks run left to right, and the next group starts
 * below the tallest column, with room for the links that loop back under the blocks.
 */
export function layeredLayout(instances: Instance[], connections: Connection[], heights: Record<string, number> = {}): Positions {
  const rank = ranksOf(instances, connections);
  const ids = new Set(instances.map((i) => i.id));
  const group = new Map<string, string>();
  const find = (id: string): string => {
    let root = id;
    while ((group.get(root) ?? root) !== root) root = group.get(root)!;
    return root;
  };
  for (const conn of connections) {
    const a = endpoint(conn.from)[0];
    const b = endpoint(conn.to)[0];
    if (ids.has(a) && ids.has(b) && find(a) !== find(b)) group.set(find(b), find(a));
  }
  const groups = new Map<string, Instance[]>();
  for (const inst of instances) groups.set(find(inst.id), [...(groups.get(find(inst.id)) ?? []), inst]);
  const positions: Positions = {};
  let top = 60;
  for (const members of groups.values()) {
    const nextY = new Map<number, number>();
    let bottom = top;
    for (const inst of members) {
      const r = rank.get(inst.id) ?? 0;
      const groupLinks = connections.filter((c) => members.some((m) => m.id === endpoint(c.from)[0]));
      const y = nextY.get(r) ?? top + (spanned(rank, groupLinks, r) ? SKIP_DROP_Y : 0);
      const height = Math.max(heights[inst.id] ?? 0, 150);
      positions[inst.id] = { x: 40 + r * NODE_PITCH_X, y };
      nextY.set(r, y + height + 110);
      bottom = Math.max(bottom, y + height);
    }
    top = bottom + 130;
  }
  return positions;
}

/**
 * Lane layout: x by rank, and a slot inside the lane of the domain the instance is placed on.
 * Positions hold x and the vertical offset inside the lane, so a placement change moves the node.
 */
export function laneLayout(instances: Instance[], connections: Connection[], laneOf: (id: string) => string, known: Positions): Positions {
  const rank = ranksOf(instances, connections);
  const taken = new Map<string, number>();
  const positions: Positions = {};
  for (const inst of instances) {
    if (known[inst.id]) {
      positions[inst.id] = known[inst.id];
      continue;
    }
    const r = rank.get(inst.id) ?? 0;
    const key = `${laneOf(inst.id)}|${r}`;
    const n = taken.get(key) ?? 0;
    taken.set(key, n + 1);
    positions[inst.id] = { x: 44 + r * 380, y: LANE_PAD + n * LANE_SLOT };
  }
  return positions;
}

/* ---- XCVR2 hook: interface style stream (host/wf/streams.py) ---------------------------------------------- */

/** Sample types of a stream: complex 16-bit or 32-bit integers, complex 32-bit floats (types.ts SampleType). */
export const STREAM_SAMPLE_TYPES: readonly SampleType[] = ["ci16", "ci32", "cf32"];
/** What a new stream starts with: 256 ci16 samples per block at 1 MHz. */
export const STREAM_DEFAULTS = { sample_type: "ci16", block_samples: 256, rate_hz: 1_000_000 } as const;
/** Largest block: 2 * block_samples I/Q values must fit an array field (65535 elements). */
export const STREAM_MAX_BLOCK_SAMPLES = 32767;

/** True when every interface is a stream: the model then needs no hand-written message (the schema allows none). */
export function onlyStreams(model: Model): boolean {
  return model.interfaces.length > 0 && model.interfaces.every((i) => i.style === "stream");
}

/** The id of the message the compiler generates for a stream interface. */
export function streamBlockId(iface: Interface): string {
  return `${iface.id}Block`;
}

function rateText(hz: number | undefined): string {
  if (hz === undefined || !Number.isFinite(hz)) return "?";
  if (hz >= 1e6) return `${+(hz / 1e6).toPrecision(6)} MHz`;
  if (hz >= 1e3) return `${+(hz / 1e3).toPrecision(6)} kHz`;
  return `${hz} Hz`;
}

/** Short label of a stream: sample type, block size and rate. */
export function streamLabel(iface: Interface): string {
  return `${iface.sample_type ?? "?"} ×${iface.block_samples ?? "?"} @ ${rateText(iface.rate_hz)}`;
}

/** Tooltip of a stream: what the generated message holds. */
export function streamDetail(iface: Interface): string {
  return `stream of ${iface.sample_type ?? "?"} samples at ${rateText(iface.rate_hz)}, up to ${iface.block_samples ?? "?"} per block `
    + `(generated message ${streamBlockId(iface)}: channel, flags, burst_id, block_seq, first_sample, time_ns, count, iq)`;
}

/** Check of the block size field: a whole number 1..32767. */
export function checkBlockSamples(text: string): { ok: true; value: number } | { ok: false; error: string } {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return { ok: false, error: "a whole number of samples is required" };
  const value = Number(trimmed);
  if (value < 1 || value > STREAM_MAX_BLOCK_SAMPLES) return { ok: false, error: `1..${STREAM_MAX_BLOCK_SAMPLES} samples per block` };
  return { ok: true, value };
}

/** Check of the sample rate field: a finite number above 0 (Hz). */
export function checkSampleRate(text: string): { ok: true; value: number } | { ok: false; error: string } {
  const parsed = checkScalar("f64", text);
  if (!parsed.ok) return parsed;
  if (!(parsed.value > 0)) return { ok: false, error: "the sample rate must be above 0 Hz" };
  return parsed;
}

/** Problems of a stream interface as the compiler would see them (schema keys and rule E-STREAM-01), or []. */
export function streamProblems(model: Model, iface: Interface): string[] {
  if (iface.style !== "stream") return [];
  const out: string[] = [];
  if (!STREAM_SAMPLE_TYPES.includes(iface.sample_type as SampleType)) out.push("sample_type must be ci16, ci32 or cf32");
  if (!Number.isInteger(iface.block_samples) || iface.block_samples! < 1 || iface.block_samples! > STREAM_MAX_BLOCK_SAMPLES) {
    out.push(`block_samples must be a whole number 1..${STREAM_MAX_BLOCK_SAMPLES}`);
  }
  if (typeof iface.rate_hz !== "number" || !(iface.rate_hz > 0)) out.push("rate_hz must be above 0");
  const block = streamBlockId(iface);
  if (model.messages.some((m) => m.id === block)) out.push(`message '${block}' already exists: the stream generates it (E-STREAM-01)`);
  if (block.length > 64) out.push(`the generated message id '${block}' is longer than 64 characters (E-STREAM-01)`);
  return out;
}

/**
 * Change the style of an interface in place, keeping what it carried where the new style has a place for it:
 * push, request_reply and operations share their messages; a stream has no message (it is generated) and
 * gets STREAM_DEFAULTS, or keeps its sample keys; leaving stream for another style starts from `firstMessage`.
 */
export function setInterfaceStyle(target: Interface, next: Interface["style"], firstMessage: string): void {
  const seed = target.message ?? target.request ?? target.operations?.[0]?.request ?? firstMessage;
  const reply = target.reply ?? target.operations?.[0]?.reply ?? seed;
  const stream = { sample_type: target.sample_type, block_samples: target.block_samples, rate_hz: target.rate_hz };
  delete target.message; delete target.request; delete target.reply; delete target.operations;
  delete target.sample_type; delete target.block_samples; delete target.rate_hz;
  target.style = next;
  if (next === "push") target.message = seed;
  else if (next === "request_reply") { target.request = seed; target.reply = reply; }
  else if (next === "operations") target.operations = [{ id: "call", request: seed, reply }];
  else {
    target.sample_type = stream.sample_type ?? STREAM_DEFAULTS.sample_type;
    target.block_samples = stream.block_samples ?? STREAM_DEFAULTS.block_samples;
    target.rate_hz = stream.rate_hz ?? STREAM_DEFAULTS.rate_hz;
  }
}
