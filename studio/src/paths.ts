// Turns the JSON-pointer-like path of a diagnostic into something a person can read and
// something the UI can select.
import type { Model } from "./types";

export type PathTarget =
  | { kind: "instance"; id: string }
  | { kind: "connection"; id: string }
  | { kind: "component"; id: string }
  | { kind: "types" }
  | { kind: "deployment"; id: string; instance?: string; connection?: string }
  | { kind: "model" };

export interface ResolvedPath { label: string; target: PathTarget | null }

export function resolvePath(model: Model | null, path: string): ResolvedPath {
  const seg = path.split("/").filter((s) => s.length > 0);
  if (!model || seg.length === 0) return { label: "model", target: model ? { kind: "model" } : null };
  const at = <T,>(list: T[] | undefined, index: string | undefined): T | undefined =>
    list && index !== undefined && /^\d+$/.test(index) ? list[Number(index)] : undefined;

  if (seg[0] === "assembly" && seg[1] === "instances") {
    const inst = at(model.assembly.instances, seg[2]);
    if (inst) {
      const prop = seg[3] === "properties" && seg[4] ? ` › property ${seg[4]}` : "";
      return { label: `instance ${inst.id}${prop}`, target: { kind: "instance", id: inst.id } };
    }
    return { label: "assembly › instances", target: null };
  }
  if (seg[0] === "assembly" && seg[1] === "connections") {
    const conn = at(model.assembly.connections, seg[2]);
    if (conn) return { label: `connection ${conn.id}`, target: { kind: "connection", id: conn.id } };
    return { label: "assembly › connections", target: null };
  }
  if (seg[0] === "components") {
    const comp = at(model.components, seg[1]);
    if (!comp) return { label: "components", target: null };
    let label = `component ${comp.id}`;
    if (seg[2] === "implementations") {
      const impl = at(comp.implementations, seg[3]);
      if (impl) label += ` › implementation ${impl.id}`;
      if (impl && seg[4] === "timers") label += ` › timer ${at(impl.timers, seg[5])?.id ?? seg[5]}`;
      if (impl && seg[4] === "handlers") label += ` › handler ${at(impl.handlers, seg[5])?.port ?? seg[5]}`;
    } else if (seg[2] === "ports") {
      label += ` › port ${at(comp.ports, seg[3])?.id ?? seg[3] ?? ""}`;
    } else if (seg[2] === "properties") {
      label += ` › property ${at(comp.properties, seg[3])?.id ?? seg[3] ?? ""}`;
    }
    return { label, target: { kind: "component", id: comp.id } };
  }
  if (seg[0] === "messages") {
    const msg = at(model.messages, seg[1]);
    return { label: msg ? `message ${msg.id}` : "messages", target: { kind: "types" } };
  }
  if (seg[0] === "interfaces") {
    const iface = at(model.interfaces, seg[1]);
    return { label: iface ? `interface ${iface.id}` : "interfaces", target: { kind: "types" } };
  }
  if (seg[0] === "deployments") {
    const dep = at(model.deployments, seg[1]);
    if (!dep) return { label: "deployments", target: null };
    if (seg[2] === "placements") {
      const placement = at(dep.placements, seg[3]);
      return {
        label: `deployment ${dep.id} › placement ${placement?.instance ?? seg[3] ?? ""}`,
        target: { kind: "deployment", id: dep.id, instance: placement?.instance },
      };
    }
    if (seg[2] === "bindings") {
      const binding = at(dep.bindings, seg[3]);
      return {
        label: `deployment ${dep.id} › binding ${binding?.connection ?? seg[3] ?? ""}`,
        target: { kind: "deployment", id: dep.id, connection: binding?.connection },
      };
    }
    return { label: `deployment ${dep.id}`, target: { kind: "deployment", id: dep.id } };
  }
  return { label: path, target: null };
}

/** Deployment a diagnostic belongs to, when its path is inside one. */
export function deploymentOfPath(model: Model | null, path: string): string | null {
  const match = /^\/deployments\/(\d+)/.exec(path);
  return match && model ? model.deployments[Number(match[1])]?.id ?? null : null;
}
