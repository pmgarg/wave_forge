// Pure edit operations on a model draft. Every user action is one transaction built from
// these. They keep references consistent (rename and delete cascades) and choose defaults;
// they do not judge whether the result is valid: that is the service's job.
import type {
  Component, Connection, Deployment, Instance, LibraryEntry, Model, PackSummary, Placement, Port, Scalar, TargetKind,
} from "./types";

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

export function messageOfConnection(model: Model, conn: Connection): string | undefined {
  const port = portOf(model, conn.from);
  return port ? model.interfaces.find((i) => i.id === port.interface)?.message : undefined;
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

/** What the canvas lets the user draw; the service still validates the result. */
export function canConnect(model: Model, from: string, to: string): boolean {
  const a = portOf(model, from);
  const b = portOf(model, to);
  if (!a || !b || a.direction !== "uses" || b.direction !== "provides") return false;
  if (a.interface !== b.interface) return false;
  return !model.assembly.connections.some((c) => c.from === from);
}

export function renameMessage(model: Model, oldId: string, newId: string): void {
  for (const msg of model.messages) if (msg.id === oldId) msg.id = newId;
  for (const iface of model.interfaces) if (iface.message === oldId) iface.message = newId;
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
    else if (existing.message !== iface.message) conflicts.push(`interface '${iface.id}' already exists with message '${existing.message}'; the model's definition is kept`);
  }
  const existing = model.components.find((c) => c.id === entry.component.id);
  if (!existing) model.components.push(structuredClone(entry.component));
  else if (!same(existing, entry.component)) conflicts.push(`component '${entry.component.id}' already exists in the model; the model's definition is used`);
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
    positions[id] = { x: 40 + r * 340, y: 60 + row * 260 };
  }
  return positions;
}
