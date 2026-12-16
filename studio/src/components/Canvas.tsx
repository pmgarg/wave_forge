import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent, MouseEvent as ReactMouseEvent } from "react";
import {
  Background, BackgroundVariant, Controls, MarkerType, MiniMap, Panel, ReactFlow, applyEdgeChanges, applyNodeChanges, useReactFlow, useUpdateNodeInternals,
} from "@xyflow/react";
import type { Connection as FlowConnection, EdgeChange, FinalConnectionState, NodeChange, OnSelectionChangeParams } from "@xyflow/react";
import { useStudio } from "../studio";
import type { Studio } from "../studio";
import {
  LANE_EMPTY, LANE_GAP, LANE_PAD, addConnection, addImplementation, addInstance, autoLayout, canConnect, compatibleComponents, componentOf,
  connectProblem, copyInstances, endpoint, estimateNodeHeight, laneLayout, layeredLayout, interfaceDetail, interfaceLabel, interfaceOfConnection, mergeLibrary, messageOfConnection, operationsOf, pasteInstances, placeOnDomain,
  portOf, removeConnection, removeInstance,
} from "../modelOps";
import type { Clip, PortChoice } from "../modelOps";
import { ConnectionEdge, KIND_COLOURS, KIND_TEXT, KIND_WIDTH } from "./ConnectionEdge";
import type { ConnectionFlowEdge, LinkKind } from "./ConnectionEdge";
import { InstanceNode, KIND_LABEL, LaneNode } from "./InstanceNode";
import type { InstanceFlowNode, LaneFlowNode, StudioNode } from "./InstanceNode";
import { resolvePath } from "../paths";
import type { ConnectionCounters, LinkClass, PackDomain, Port, Positions, TargetKind } from "../types";

export const DRAG_MIME = "application/x-waveforge-component";
const nodeTypes = { instance: InstanceNode, lane: LaneNode };
const edgeTypes = { connection: ConnectionEdge };
const DELETE_KEYS = ["Backspace", "Delete"];
const NODE_WIDTH = 236;
const LANE_LEFT = 24;

interface Lane { id: string; kind: TargetKind | "none"; os: string }
interface MenuItem { label: string; hint?: string; danger?: boolean; disabled?: boolean; action: () => void }
interface MenuState { x: number; y: number; title?: string; items: MenuItem[] }
interface QuickState { x: number; y: number; flow: { x: number; y: number }; instance: string; port: Port; choices: PortChoice[] }

/**
 * Counters of one connection of the model. A request/reply or operations link is carried by one lowered
 * connection per direction (`<id>__<operation>`, `<id>__<operation>_reply`); their counters are added up.
 */
function countersOf(all: Record<string, ConnectionCounters> | undefined, id: string): ConnectionCounters | null {
  if (!all) return null;
  if (all[id]) return all[id];
  const parts = Object.entries(all).filter(([key]) => key.startsWith(id + "__"));
  if (parts.length === 0) return null;
  const total: ConnectionCounters = {};
  for (const [, part] of parts) {
    for (const key of ["sent", "delivered", "full", "dropped", "deadline_miss", "errors"] as const) {
      if (typeof part[key] === "number") total[key] = (total[key] ?? 0) + (part[key] as number);
    }
  }
  return total;
}

const isInstance = (node: StudioNode): node is InstanceFlowNode => node.type === "instance";
const isText = (target: EventTarget | null) => target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement
  || target instanceof HTMLSelectElement || (target instanceof HTMLElement && target.isContentEditable);

export function Canvas() {
  const studio = useStudio();
  const { model, layout, layoutMode, deployment, deploymentId, pack, selection, transports, diagnostics, diagnosticsModel, results } = studio;
  const packs = studio.session.packs;
  const flow = useReactFlow<StudioNode, ConnectionFlowEdge>();
  const wrapper = useRef<HTMLDivElement>(null);
  const [nodes, setNodes] = useState<StudioNode[]>([]);
  const [edges, setEdges] = useState<ConnectionFlowEdge[]>([]);
  const nodesRef = useRef(nodes);
  nodesRef.current = nodes;
  const [snap, setSnap] = useState(true);
  const [minimap, setMinimap] = useState(true);
  const [help, setHelp] = useState(false);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [quick, setQuick] = useState<QuickState | null>(null);
  const clip = useRef<{ clip: Clip; positions: Positions; pastes: number } | null>(null);

  // --- lanes: one per domain of the board, plus one for instances that are not placed ----
  const placementOf = useCallback((id: string) => deployment?.placements.find((p) => p.instance === id), [deployment]);
  const unplaced = deployment ? model.assembly.instances.filter((i) => !placementOf(i.id)).length : 0;
  const lanes: Lane[] = useMemo(() => {
    const list: Lane[] = (pack?.domains ?? []).map((d: PackDomain) => ({ id: d.id, kind: d.kind, os: d.os }));
    if (unplaced > 0 || list.length === 0) list.push({ id: "", kind: "none", os: "" });
    return list;
  }, [pack, unplaced]);
  const laneIndex = useCallback((id: string) => {
    const domain = placementOf(id)?.domain ?? "";
    const index = lanes.findIndex((lane) => lane.id === domain);
    return index < 0 ? lanes.length - 1 : index;
  }, [lanes, placementOf]);

  // --- positions. Free mode stores absolute positions; lane mode stores x and the offset inside the lane.
  const stored: Positions = useMemo(() => {
    if (layoutMode === "lanes") {
      return laneLayout(model.assembly.instances, model.assembly.connections, (id) => placementOf(id)?.domain ?? "", layout.lane_nodes ?? {});
    }
    return autoLayout(model.assembly.instances, model.assembly.connections, layout.nodes);
  }, [layoutMode, model.assembly.instances, model.assembly.connections, layout.nodes, layout.lane_nodes, placementOf]);
  /** Lane tops and heights: a lane is as tall as its lowest block needs; an empty lane is a short drop target. */
  const laneGeom = useMemo(() => {
    const heights = lanes.map(() => LANE_EMPTY);
    if (layoutMode === "lanes") {
      for (const inst of model.assembly.instances) {
        const index = laneIndex(inst.id);
        const bottom = (stored[inst.id]?.y ?? LANE_PAD) + estimateNodeHeight(componentOf(model, inst.component), Boolean(results?.instances[inst.id])) + 18;
        heights[index] = Math.max(heights[index], bottom);
      }
    }
    let top = 0;
    return heights.map((height) => { const g = { top, height }; top += height + LANE_GAP; return g; });
  }, [lanes, layoutMode, model, stored, laneIndex, results]);
  const positions: Positions = useMemo(() => {
    if (layoutMode !== "lanes") return stored;
    return Object.fromEntries(Object.entries(stored).map(([id, p]) => [id, { x: p.x, y: (laneGeom[laneIndex(id)]?.top ?? 0) + p.y }]));
  }, [layoutMode, stored, laneIndex, laneGeom]);
  // An automatic position is computed once per node and then kept, so that later edits
  // (a deleted connection, say) never move the picture around.
  useEffect(() => {
    const known = layoutMode === "lanes" ? layout.lane_nodes ?? {} : layout.nodes;
    const missing = model.assembly.instances.filter((i) => !known[i.id]);
    if (missing.length > 0) studio.adoptPositions(Object.fromEntries(missing.map((i) => [i.id, stored[i.id]])));
  }, [model.assembly.instances, layout.nodes, layout.lane_nodes, layoutMode, stored, studio.adoptPositions]);

  const errorInstances = useMemo(() => {
    const ids = new Set<string>();
    for (const diag of diagnostics) {
      if (diag.severity !== "error") continue;
      const target = resolvePath(diagnosticsModel, diag.path).target;
      if (target?.kind === "instance") ids.add(target.id);
    }
    return ids;
  }, [diagnostics, diagnosticsModel]);

  // Nodes are a projection of the model; React Flow's own bookkeeping (measured size,
  // selection, position while dragging) is carried over from the previous projection.
  useEffect(() => {
    setNodes((previous) => {
      const old = new Map(previous.map((n) => [n.id, n]));
      const domains = new Map((pack?.domains ?? []).map((d) => [d.id, d]));
      const instances: StudioNode[] = model.assembly.instances.map((instance) => {
        const before = old.get(instance.id);
        const placement = placementOf(instance.id);
        const domain = placement ? domains.get(placement.domain) : undefined;
        const component = model.components.find((c) => c.id === instance.component);
        const connected = model.assembly.connections.flatMap((c) =>
          [c.from, c.to].filter((ref) => endpoint(ref)[0] === instance.id).map((ref) => endpoint(ref)[1]));
        const portMessages: Record<string, string> = {};
        for (const port of component?.ports ?? []) {
          const message = interfaceLabel(model.interfaces.find((i) => i.id === port.interface));
          if (message) portMessages[port.id] = message;
        }
        const node: InstanceFlowNode = {
          ...((before && isInstance(before) ? before : {}) as Partial<InstanceFlowNode>),
          id: instance.id,
          type: "instance",
          zIndex: 2,
          position: before?.dragging ? before.position : positions[instance.id],
          data: {
            instance, component,
            domainId: placement?.domain ?? null,
            domainKind: domain?.kind ?? null,
            implementation: placement?.implementation ?? null,
            process: placement?.process ?? null,
            connected, portMessages,
            hasError: errorInstances.has(instance.id),
            results: results?.instances[instance.id] ?? null,
          },
        };
        return node;
      });
      if (layoutMode !== "lanes") return instances;
      const right = Math.max(1060, ...Object.values(positions).map((p) => p.x + NODE_WIDTH + 70));
      const bands: LaneFlowNode[] = lanes.map((lane, index) => ({
        id: `lane:${lane.id || "none"}`,
        type: "lane",
        position: { x: 0, y: laneGeom[index].top },
        draggable: false, selectable: false, focusable: false, deletable: false, connectable: false,
        zIndex: -1,
        style: { pointerEvents: "none" as const },
        data: {
          domainId: lane.id, kind: lane.kind, os: lane.os, width: right, height: laneGeom[index].height,
          count: model.assembly.instances.filter((i) => (placementOf(i.id)?.domain ?? "") === lane.id).length,
        },
      }));
      return [...bands, ...instances];
    });
  }, [model, pack, positions, errorInstances, layoutMode, lanes, laneGeom, placementOf, results]);

  useEffect(() => {
    setEdges((previous) => {
      const old = new Map(previous.map((e) => [e.id, e]));
      const result: ConnectionFlowEdge[] = [];
      model.assembly.connections.forEach((conn, order) => {
        const [source, sourceHandle] = endpoint(conn.from);
        const [target, targetHandle] = endpoint(conn.to);
        const resolves = (inst: string, port: string, direction: string) =>
          !!componentOf(model, inst)?.ports.some((p) => p.id === port && p.direction === direction);
        if (!resolves(source, sourceHandle, "uses") || !resolves(target, targetHandle, "provides")) return;
        const binding = deployment?.bindings.find((b) => b.connection === conn.id);
        const info = transports?.deployment === deployment?.id ? transports?.connections[conn.id] : undefined;
        const chosen = info?.transports.find((t) => t.id === binding?.transport);
        const problem = binding && info ? (chosen ? (chosen.legal ? null : chosen.reason) : info.selected_reason ?? null) : null;
        const linkClass: LinkClass = conn.class;
        const scope = info?.link?.scope ?? null;
        let linkKind: LinkKind = "unbound";
        if (binding) {
          if (binding.transport.startsWith("axi")) linkKind = "axi";
          else if (scope ? scope === "intra_process" : ["local_queue", "direct"].includes(binding.transport)) linkKind = "local";
          else linkKind = "ipc";
        }
        const iface = interfaceOfConnection(model, conn);
        const twoWay = operationsOf(iface).some((op) => !!op.reply);
        result.push({
          ...(old.get(conn.id) ?? {}),
          id: conn.id,
          type: "connection",
          source, sourceHandle, target, targetHandle,
          zIndex: 1,
          markerEnd: { type: MarkerType.ArrowClosed, color: KIND_COLOURS[linkKind], width: 16, height: 16 },
          // A link with replies is drawn with an arrow at both ends.
          markerStart: twoWay ? { type: MarkerType.ArrowClosed, color: KIND_COLOURS[linkKind], width: 16, height: 16 } : undefined,
          data: {
            linkClass, linkKind, scope,
            style: iface?.style ?? "push", twoWay, detail: interfaceDetail(iface),
            message: messageOfConnection(model, conn) ?? "",
            transport: binding?.transport ?? null,
            transportProblem: problem,
            order,
            counters: countersOf(results?.connections, conn.id),
          },
        });
      });
      return result;
    });
  }, [model, deployment, transports, results]);

  // A selection made elsewhere (diagnostics, inspector) is mirrored onto the canvas.
  useEffect(() => {
    if (!selection) return;
    setNodes((previous) => {
      const wanted = (n: StudioNode) => selection.kind === "instance" && n.id === selection.id;
      if (selection.kind === "instance" && previous.some((n) => wanted(n) && n.selected)) return previous;
      return previous.map((n) => (!!n.selected === wanted(n) ? n : { ...n, selected: wanted(n) }));
    });
    setEdges((previous) => {
      const wanted = (e: ConnectionFlowEdge) => selection.kind === "connection" && e.id === selection.id;
      if (selection.kind === "connection" && previous.some((e) => wanted(e) && e.selected)) return previous;
      return previous.map((e) => (!!e.selected === wanted(e) ? e : { ...e, selected: wanted(e) }));
    });
  }, [selection]);

  const onNodesChange = useCallback((changes: NodeChange<StudioNode>[]) => {
    setNodes((previous) => applyNodeChanges(changes.filter((c) => c.type !== "remove"), previous));
  }, []);
  const onEdgesChange = useCallback((changes: EdgeChange<ConnectionFlowEdge>[]) => {
    setEdges((previous) => applyEdgeChanges(changes.filter((c) => c.type !== "remove"), previous));
  }, []);
  const onSelectionChange = useCallback(({ nodes: selectedNodes, edges: selectedEdges }: OnSelectionChangeParams) => {
    const picked = selectedNodes.filter((n) => n.type === "instance");
    if (picked.length > 0) studio.select({ kind: "instance", id: picked[0].id });
    else if (selectedEdges.length > 0) studio.select({ kind: "connection", id: selectedEdges[0].id });
    else studio.select(null);
  }, [studio.select]);

  // --- placement by lane -----------------------------------------------------------------
  const touching = useCallback((ids: string[]) => model.assembly.connections
    .filter((c) => ids.includes(endpoint(c.from)[0]) || ids.includes(endpoint(c.to)[0])).map((c) => c.id), [model.assembly.connections]);

  /** Place instances on a domain of the selected deployment and rebind the links that touch them. */
  const moveToDomain = useCallback((ids: string[], domainId: string, amend = false) => {
    if (!deploymentId || !domainId) return;
    const missing: { component: string; kind: TargetKind; instances: string[] }[] = [];
    const changed = studio.edit((draft) => {
      for (const id of ids) {
        const outcome = placeOnDomain(draft, deploymentId, id, domainId, packs);
        const comp = componentOf(draft, id);
        if (outcome.missing && comp) {
          const entry = missing.find((m) => m.component === comp.id);
          if (entry) entry.instances.push(id); else missing.push({ component: comp.id, kind: outcome.missing, instances: [id] });
        }
      }
    }, { amend });
    if (changed) void studio.autoBind([deploymentId], touching(ids), true);
    for (const gap of missing) {
      studio.toast(`${gap.component} has no ${gap.kind} implementation, so ${gap.instances.join(", ")} cannot run on ${domainId}.`, {
        kind: "warn",
        actionLabel: `Add ${gap.kind} implementation`,
        action: () => {
          const done = studio.edit((draft) => {
            const comp = draft.components.find((c) => c.id === gap.component);
            if (!comp) return;
            if (!comp.implementations.some((i) => i.target_kind === gap.kind)) addImplementation(comp, gap.kind, draft.interfaces);
            for (const id of gap.instances) placeOnDomain(draft, deploymentId, id, domainId, packs);
          });
          if (done) void studio.autoBind([deploymentId], touching(gap.instances), true);
        },
      });
    }
  }, [deploymentId, packs, studio.edit, studio.autoBind, studio.toast, touching]);

  /** Store canvas positions for nodes; in lane mode the lane under a node also decides its domain. */
  const storePositions = useCallback((moved: Positions, heights: Record<string, number> = {}, amend = false) => {
    if (layoutMode !== "lanes") {
      // Freeze every automatic position as well, so one move does not re-flow the rest.
      studio.setNodePositions({ ...stored, ...moved });
      return;
    }
    const next: Positions = { ...stored };
    const byDomain = new Map<string, string[]>();
    for (const [id, pos] of Object.entries(moved)) {
      const height = heights[id] ?? 150;
      // The lane under the block's upper part decides; below the last lane counts as the last lane.
      const probe = pos.y + Math.min(height / 2, 50);
      let index = laneGeom.findIndex((g) => probe < g.top + g.height + LANE_GAP);
      if (index < 0) index = lanes.length - 1;
      const offset = Math.max(LANE_PAD - 6, Math.min(420, pos.y - laneGeom[index].top));
      next[id] = { x: Math.max(LANE_LEFT, pos.x), y: offset };
      const lane = lanes[index];
      if (lane.id && lane.id !== (placementOf(id)?.domain ?? "")) byDomain.set(lane.id, [...(byDomain.get(lane.id) ?? []), id]);
    }
    studio.setNodePositions(next);
    for (const [domainId, ids] of byDomain) moveToDomain(ids, domainId, amend);
  }, [layoutMode, stored, lanes, laneGeom, placementOf, moveToDomain, studio.setNodePositions]);

  const onNodeDragStop = useCallback((_event: unknown, _node: StudioNode, dragged: StudioNode[]) => {
    const moved: Positions = {};
    const heights: Record<string, number> = {};
    for (const node of dragged) {
      if (!isInstance(node)) continue;
      moved[node.id] = { x: node.position.x, y: node.position.y };
      heights[node.id] = node.measured?.height ?? 150;
    }
    storePositions(moved, heights);
  }, [storePositions]);

  // --- connecting ------------------------------------------------------------------------
  const isValidConnection = useCallback((candidate: FlowConnection | ConnectionFlowEdge) => {
    if (!candidate.source || !candidate.target || !candidate.sourceHandle || !candidate.targetHandle) return false;
    return canConnect(model, `${candidate.source}.${candidate.sourceHandle}`, `${candidate.target}.${candidate.targetHandle}`);
  }, [model]);

  const onConnect = useCallback((connection: FlowConnection) => {
    const from = `${connection.source}.${connection.sourceHandle}`;
    const to = `${connection.target}.${connection.targetHandle}`;
    let created = "";
    const changed = studio.edit((draft) => {
      if (canConnect(draft, from, to)) created = addConnection(draft, from, to);
    });
    if (changed && created) {
      studio.select({ kind: "connection", id: created });
      // Ask the service which transports are legal and bind the new link in every deployment.
      void studio.autoBind(undefined, [created], true);
    }
  }, [studio.edit, studio.select, studio.autoBind]);

  const localPoint = useCallback((clientX: number, clientY: number) => {
    const box = wrapper.current?.getBoundingClientRect();
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) };
  }, []);

  /** A link dragged onto nothing offers matching components; onto a port that cannot take it, the reason. */
  const onConnectEnd = useCallback((event: MouseEvent | TouchEvent, state: FinalConnectionState) => {
    if (state.isValid || !state.fromHandle?.id || !state.fromNode) return;
    const origin = `${state.fromNode.id}.${state.fromHandle.id}`;
    const port = portOf(model, origin);
    if (!port) return;
    if (state.toHandle?.id && state.toNode) {
      const other = `${state.toNode.id}.${state.toHandle.id}`;
      const reason = port.direction === "uses" ? connectProblem(model, origin, other) : connectProblem(model, other, origin);
      if (reason) studio.toast(`Cannot connect: ${reason}.`, { kind: "warn" });
      return;
    }
    const point = "changedTouches" in event ? event.changedTouches[0] : event;
    const target = event.target as HTMLElement | null;
    if (!target?.classList.contains("react-flow__pane")) return;
    if (port.direction === "uses" && model.assembly.connections.some((c) => c.from === origin)) {
      studio.toast(`Cannot connect: ${origin} is already connected; a uses port has one link.`, { kind: "warn" });
      return;
    }
    const choices = compatibleComponents(model, studio.session.library, port);
    if (choices.length === 0) {
      studio.toast(`No component in the model or the library has a ${port.direction === "uses" ? "provides" : "uses"} port for ${port.interface}.`, { kind: "warn" });
      return;
    }
    const local = localPoint(point.clientX, point.clientY);
    setMenu(null);
    setQuick({ ...local, flow: flow.screenToFlowPosition({ x: point.clientX, y: point.clientY }), instance: state.fromNode.id, port, choices });
  }, [model, studio.session.library, studio.toast, flow, localPoint]);

  const quickCreate = useCallback((choice: PortChoice) => {
    if (!quick) return;
    let created = "";
    let link = "";
    studio.edit((draft) => {
      if (choice.source === "library") {
        const entry = studio.session.library.find((e) => e.component.id === choice.componentId);
        if (!entry) return;
        mergeLibrary(draft, entry);
      }
      created = addInstance(draft, choice.componentId, packs);
      // Start on the domain of the block it is wired to, when the new component can run there.
      const origin = draft.deployments.find((d) => d.id === deploymentId)?.placements.find((p) => p.instance === quick.instance);
      if (origin && layoutMode !== "lanes") placeOnDomain(draft, deploymentId, created, origin.domain, packs);
      const mine = `${created}.${choice.portId}`;
      const theirs = `${quick.instance}.${quick.port.id}`;
      const [from, to] = quick.port.direction === "uses" ? [theirs, mine] : [mine, theirs];
      if (canConnect(draft, from, to)) link = addConnection(draft, from, to);
    });
    setQuick(null);
    if (!created) return;
    const spot = { x: Math.round(quick.flow.x - (quick.port.direction === "uses" ? 0 : NODE_WIDTH)), y: Math.round(quick.flow.y - 70) };
    storePositions({ [created]: spot }, {}, true);
    studio.select({ kind: "instance", id: created });
    void studio.autoBind(undefined, link ? [link] : [], true);
  }, [quick, studio, packs, deploymentId, layoutMode, storePositions]);

  const onDelete = useCallback(({ nodes: goneNodes, edges: goneEdges }: { nodes: StudioNode[]; edges: ConnectionFlowEdge[] }) => {
    studio.edit((draft) => {
      for (const edge of goneEdges) removeConnection(draft, edge.id);
      for (const node of goneNodes) if (isInstance(node)) removeInstance(draft, node.id);
    });
  }, [studio.edit]);

  // --- palette drop ----------------------------------------------------------------------
  const onDragOver = useCallback((event: DragEvent) => {
    if (event.dataTransfer.types.includes(DRAG_MIME)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  }, []);
  const onDrop = useCallback((event: DragEvent) => {
    const raw = event.dataTransfer.getData(DRAG_MIME);
    if (!raw) return;
    event.preventDefault();
    const payload = JSON.parse(raw) as { source: "model" | "library"; id: string };
    const position = flow.screenToFlowPosition({ x: event.clientX, y: event.clientY });
    const created = createInstance(studio, payload);
    if (created) storePositions({ [created]: { x: Math.round(position.x - 110), y: Math.round(position.y - 30) } }, {}, true);
  }, [flow, studio, storePositions]);

  // --- fit, auto-layout ------------------------------------------------------------------
  const fit = useCallback(() => {
    const current = flow.getNodes();
    if (current.length === 0) return;
    const bounds = flow.getNodesBounds(current);
    // Leave room for the return links that run around and below the nodes.
    const lanesShown = current.some((n) => n.type === "lane");
    void flow.fitBounds(lanesShown
      ? { x: bounds.x - 14, y: bounds.y - 12, width: bounds.width + 28, height: bounds.height + 64 }
      : { x: bounds.x - 48, y: bounds.y - 28, width: bounds.width + 96, height: bounds.height + 150 }, { padding: 0.02, duration: 200 });
  }, [flow]);
  const fitSoon = useCallback(() => window.setTimeout(fit, 120), [fit]);
  const fitted = useRef(false);
  const updateNodeInternals = useUpdateNodeInternals();
  useEffect(() => {
    if (fitted.current || nodes.length === 0 || !nodes.filter(isInstance).every((n) => n.measured?.width)) return;
    fitted.current = true;
    const bounds = flow.getNodesBounds(nodes);
    void flow.fitBounds({ x: bounds.x - 48, y: bounds.y - 28, width: bounds.width + 96, height: bounds.height + 150 }, { padding: 0.02 });
    // The first measurement of a block can happen before its port handles are laid out (fonts still
    // loading); React Flow then has no handle positions and draws none of its links. Measure again once
    // the page has settled so every link of a freshly opened model is drawn.
    const ids = nodes.filter(isInstance).map((n) => n.id);
    const again = () => updateNodeInternals(ids);
    const frame = window.requestAnimationFrame(again);
    const later = window.setTimeout(again, 400);
    void document.fonts?.ready.then(again);
    return () => { window.cancelAnimationFrame(frame); window.clearTimeout(later); };
  }, [nodes, flow, updateNodeInternals]);

  const autoArrange = useCallback(() => {
    if (layoutMode === "lanes") {
      studio.setNodePositions({}, true);       // lane mode: recompute rank and slot from the model
    } else {
      const heights = Object.fromEntries(nodesRef.current.filter(isInstance).map((n) => [n.id, n.measured?.height ?? 150]));
      studio.setNodePositions(layeredLayout(model.assembly.instances, model.assembly.connections, heights), true);
    }
    fitSoon();
  }, [layoutMode, model.assembly.instances, model.assembly.connections, studio.setNodePositions, fitSoon]);
  const switchMode = useCallback((mode: "free" | "lanes") => {
    if (mode === layoutMode) return;
    studio.setLayoutMode(mode);
    fitSoon();
  }, [layoutMode, studio.setLayoutMode, fitSoon]);

  // --- clipboard, duplicate, select all --------------------------------------------------
  const selectedIds = useCallback(() => nodesRef.current.filter((n) => isInstance(n) && n.selected).map((n) => n.id), []);
  const copy = useCallback((ids: string[]) => {
    if (ids.length === 0) return false;
    clip.current = { clip: copyInstances(model, ids), positions: Object.fromEntries(ids.map((id) => [id, positions[id]])), pastes: 0 };
    return true;
  }, [model, positions]);
  const paste = useCallback(() => {
    const held = clip.current;
    if (!held) return;
    let renamed: Record<string, string> = {};
    const changed = studio.edit((draft) => { renamed = pasteInstances(draft, held.clip, packs); });
    if (!changed) return;
    held.pastes += 1;
    const moved: Positions = {};
    for (const [oldId, newId] of Object.entries(renamed)) {
      const base = held.positions[oldId] ?? { x: 60, y: 60 };
      moved[newId] = { x: base.x + 40 * held.pastes, y: base.y + (layoutMode === "lanes" ? 0 : 40 * held.pastes) };
    }
    if (layoutMode === "lanes") {
      const next: Positions = { ...stored };
      for (const [oldId, newId] of Object.entries(renamed)) next[newId] = { x: (stored[oldId]?.x ?? LANE_LEFT) + 40 * held.pastes, y: (stored[oldId]?.y ?? LANE_PAD) + 18 * held.pastes };
      studio.setNodePositions(next);
    } else {
      studio.setNodePositions({ ...stored, ...moved });
    }
    const fresh = new Set(Object.values(renamed));
    setNodes((previous) => previous.map((n) => ({ ...n, selected: fresh.has(n.id) })));
    studio.toast(`Pasted ${fresh.size} instance${fresh.size === 1 ? "" : "s"}.`);
  }, [studio, packs, layoutMode, stored]);
  const duplicate = useCallback((ids: string[]) => {
    if (copy(ids)) paste();
  }, [copy, paste]);
  const removeIds = useCallback((ids: string[]) => {
    studio.edit((draft) => { for (const id of ids) removeInstance(draft, id); });
  }, [studio.edit]);
  const selectAll = useCallback(() => setNodes((previous) => previous.map((n) => (isInstance(n) ? { ...n, selected: true } : n))), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenu(null);
        setQuick(null);
        setHelp(false);
        return;
      }
      if (isText(event.target) || document.querySelector(".modal-backdrop")) return;
      const mod = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      if (mod && key === "d") {
        event.preventDefault();
        duplicate(selectedIds());
      } else if (mod && key === "c") {
        if (!window.getSelection()?.toString() && copy(selectedIds())) studio.toast("Copied. Paste with Ctrl+V.");
      } else if (mod && key === "v") {
        if (clip.current) paste();
      } else if (mod && key === "a") {
        event.preventDefault();
        selectAll();
      } else if (!mod && !event.altKey && event.key === "?") {
        setHelp((open) => !open);
      } else if (!mod && !event.altKey && key === "l") {
        switchMode(layoutMode === "lanes" ? "free" : "lanes");
      } else if (!mod && !event.altKey && key === "f") {
        fit();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [duplicate, copy, paste, selectAll, selectedIds, switchMode, layoutMode, fit, studio.toast]);

  // --- context menus ---------------------------------------------------------------------
  const openMenu = (event: ReactMouseEvent | MouseEvent, title: string | undefined, items: MenuItem[]) => {
    event.preventDefault();
    setQuick(null);
    setMenu({ ...localPoint(event.clientX, event.clientY), title, items });
  };
  const onNodeContextMenu = (event: ReactMouseEvent, node: StudioNode) => {
    if (!isInstance(node)) return;
    const picked = selectedIds();
    const ids = picked.includes(node.id) ? picked : [node.id];
    const what = ids.length === 1 ? node.id : `${ids.length} instances`;
    const current = placementOf(node.id)?.domain;
    openMenu(event, what, [
      { label: "Duplicate", hint: "Ctrl+D", action: () => duplicate(ids) },
      { label: "Copy", hint: "Ctrl+C", action: () => { copy(ids); } },
      ...(pack?.domains ?? []).map((d) => ({
        label: `Run on ${d.id} (${KIND_LABEL[d.kind]})`, disabled: ids.length === 1 && d.id === current, action: () => moveToDomain(ids, d.id),
      })),
      { label: "Edit component definition", disabled: ids.length !== 1, action: () => studio.setComponentDialog({ id: node.data.instance.component }) },
      { label: "Show code", disabled: ids.length !== 1, action: () => { studio.select({ kind: "instance", id: node.id }); studio.setBottomTab("code"); } },
      { label: "Delete", hint: "Del", danger: true, action: () => removeIds(ids) },
    ]);
  };
  const onEdgeContextMenu = (event: ReactMouseEvent, edge: ConnectionFlowEdge) => {
    const info = transports?.deployment === deployment?.id ? transports?.connections[edge.id] : undefined;
    const legal = (info?.transports ?? []).filter((t) => t.legal && !t.selected);
    openMenu(event, edge.id, [
      { label: "Open in inspector", action: () => { studio.select({ kind: "connection", id: edge.id }); studio.setInspectorTab("selection"); } },
      ...legal.map((t) => ({
        label: `Use ${t.id}`, hint: t.qualification,
        action: () => { studio.edit((draft) => {
          const dep = draft.deployments.find((d) => d.id === deploymentId);
          const binding = dep?.bindings.find((b) => b.connection === edge.id);
          if (binding) { binding.transport = t.id; delete binding.config; } else dep?.bindings.push({ connection: edge.id, transport: t.id });
        }); },
      })),
      { label: "Delete", hint: "Del", danger: true, action: () => { studio.edit((draft) => removeConnection(draft, edge.id)); } },
    ]);
  };
  const onPaneContextMenu = (event: ReactMouseEvent | MouseEvent) => {
    openMenu(event, undefined, [
      { label: "Paste", hint: "Ctrl+V", disabled: !clip.current, action: paste },
      { label: "Select all", hint: "Ctrl+A", action: selectAll },
      { label: "Auto-layout", action: autoArrange },
      { label: "Fit view", hint: "F", action: fit },
      { label: layoutMode === "lanes" ? "Free layout" : "Domain lanes", hint: "L", action: () => switchMode(layoutMode === "lanes" ? "free" : "lanes") },
      { label: "Insert template…", action: () => studio.setGallery(true) },
    ]);
  };
  const closePopups = useCallback(() => {
    setMenu(null);
    setQuick(null);
  }, []);

  const kindsInUse = useMemo(() => new Set(edges.map((e) => e.data?.linkKind)), [edges]);
  const clampMenu = (x: number, y: number, rows: number) => {
    const box = wrapper.current?.getBoundingClientRect();
    return { left: Math.max(4, Math.min(x, (box?.width ?? 800) - 250)), top: Math.max(4, Math.min(y, (box?.height ?? 600) - rows * 28 - 44)) };
  };

  return (
    <div className="canvas-wrap">
      <div className="canvas-bar" data-testid="legend">
        <div className="seg" role="group" aria-label="layout mode">
          <button type="button" className={"seg-btn" + (layoutMode === "free" ? " on" : "")} onClick={() => switchMode("free")} data-testid="layout-free" title="Free layout: put blocks anywhere">Free</button>
          <button type="button" className={"seg-btn" + (layoutMode === "lanes" ? " on" : "")} onClick={() => switchMode("lanes")} data-testid="layout-lanes" title="Domain lanes: one lane per domain; drag a block into a lane to place it there (L)">Lanes</button>
        </div>
        <button type="button" className="bar-btn" onClick={autoArrange} data-testid="auto-layout" title="Arrange every block left to right by link direction">Auto-layout</button>
        <button type="button" className={"bar-btn toggle" + (snap ? " on" : "")} onClick={() => setSnap((v) => !v)} data-testid="toggle-snap" title="Snap blocks to a 20 px grid" aria-pressed={snap}>Snap</button>
        <button type="button" className={"bar-btn toggle" + (minimap ? " on" : "")} onClick={() => setMinimap((v) => !v)} data-testid="toggle-minimap" title="Show the overview map" aria-pressed={minimap}>Map</button>
        <button type="button" className="bar-btn" onClick={fit} data-testid="fit-view" title="Fit everything into view (F)">Fit</button>
        <span className="legend-sep" />
        {(pack?.domains ?? []).map((domain) => (
          <span className="legend-row" key={domain.id} data-testid={`legend-domain-${domain.id}`} title={`${domain.id}: ${domain.kind}${domain.os && domain.os !== "none" ? `, ${domain.os}` : ""}`}>
            <span className={`swatch domain-${domain.kind}`} />
            <span className="mono">{domain.id}</span>
            <span className="legend-note">{KIND_LABEL[domain.kind]}</span>
          </span>
        ))}
        {unplaced > 0 ? (
          <span className="legend-row"><span className="swatch domain-none" /><span className="legend-note">{unplaced} not placed</span></span>
        ) : null}
        {deployment && !pack ? <span className="legend-note">board pack '{deployment.board}' is not available</span> : null}
        <span className="bar-spacer" />
        <button type="button" className={"bar-btn round" + (help ? " on" : "")} onClick={() => setHelp((v) => !v)} data-testid="shortcut-help" title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">?</button>
      </div>
      <div className={`canvas mode-${layoutMode}`} ref={wrapper} onDragOver={onDragOver} onDrop={onDrop} data-testid="canvas" data-layout={layoutMode}>
        <ReactFlow<StudioNode, ConnectionFlowEdge>
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onSelectionChange={onSelectionChange}
          onNodeDragStop={onNodeDragStop}
          onConnect={onConnect}
          onConnectEnd={onConnectEnd}
          onDelete={onDelete}
          onNodeContextMenu={onNodeContextMenu}
          onEdgeContextMenu={onEdgeContextMenu}
          onPaneContextMenu={onPaneContextMenu}
          onPaneClick={closePopups}
          onMoveStart={closePopups}
          onNodeDragStart={closePopups}
          isValidConnection={isValidConnection}
          deleteKeyCode={DELETE_KEYS}
          snapToGrid={snap}
          snapGrid={[20, 20]}
          minZoom={0.25}
          maxZoom={1.5}
          connectionRadius={24}
          elevateNodesOnSelect={false}
          nodesFocusable
          edgesFocusable
        >
          <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#cbd5e1" />
          <Controls showInteractive={false} position="bottom-right" />
          {minimap ? (
            <MiniMap<StudioNode>
              position="bottom-left" pannable zoomable style={{ width: 150, height: 96 }}
              nodeColor={(node) => (node.type === "lane" ? "transparent" : ({ linux: "#7cc4ee", rtos: "#f3b660", fpga: "#74c69d" } as Record<string, string>)[String(node.data.domainKind)] ?? "#b9c1cc")}
              nodeStrokeWidth={0} maskColor="rgba(244,245,247,0.7)"
            />
          ) : null}
          <Panel position="bottom-center" className="link-legend">
            {(["local", "ipc", "axi"] as LinkKind[]).map((kind) => (
              <span className={"legend-row" + (kindsInUse.has(kind) ? "" : " unused")} key={kind} title={KIND_TEXT[kind]}>
                <svg width="22" height="10" aria-hidden="true">
                  <line x1="0" y1="5" x2="22" y2="5" stroke={KIND_COLOURS[kind]} strokeWidth={KIND_WIDTH[kind]} />
                </svg>
                <span className="legend-note">{kind === "local" ? "in-process" : kind === "ipc" ? "inter-domain" : "AXI"}</span>
              </span>
            ))}
          </Panel>
          {model.assembly.instances.length === 0 ? (
            <Panel position="top-center">
              <div className="canvas-hint" data-testid="canvas-empty">
                <strong>Start the architecture.</strong> Drag a component from the palette onto the canvas, or
                <button type="button" className="link-btn" onClick={() => studio.setGallery(true)}>insert a template</button>.
                Then drag from a port dot onto empty canvas to add a matching block.
              </div>
            </Panel>
          ) : null}
        </ReactFlow>
        {menu ? (
          <div className="ctx-menu" style={clampMenu(menu.x, menu.y, menu.items.length)} data-testid="context-menu" role="menu">
            {menu.title ? <div className="ctx-title mono">{menu.title}</div> : null}
            {menu.items.map((item) => (
              <button type="button" role="menuitem" key={item.label} className={"ctx-item" + (item.danger ? " danger" : "")} disabled={item.disabled}
                onClick={() => { setMenu(null); item.action(); }}>
                <span>{item.label}</span>{item.hint ? <span className="ctx-hint">{item.hint}</span> : null}
              </button>
            ))}
          </div>
        ) : null}
        {quick ? (
          <div className="ctx-menu quick" style={clampMenu(quick.x, quick.y, quick.choices.length + 1)} data-testid="quick-connect" role="menu">
            <div className="ctx-title">
              {quick.port.direction === "uses" ? "Send" : "Receive"} <span className="mono">{quick.port.interface}</span> {quick.port.direction === "uses" ? "to a new" : "from a new"}…
            </div>
            {quick.choices.map((choice) => (
              <button type="button" role="menuitem" key={`${choice.source}:${choice.componentId}.${choice.portId}`} className="ctx-item"
                onClick={() => quickCreate(choice)} data-testid={`quick-${choice.componentId}-${choice.portId}`}>
                <span><span className="mono">{choice.componentId}</span><span className="ctx-port mono">.{choice.portId}</span></span>
                <span className="ctx-hint">{choice.source === "library" ? "library · " : ""}{choice.targets.join(", ")}</span>
              </button>
            ))}
          </div>
        ) : null}
        {help ? (
          <div className="help-pop" data-testid="help-popover" role="dialog" aria-label="Keyboard shortcuts">
            <div className="help-title">Shortcuts and gestures<button type="button" className="link-btn" onClick={() => setHelp(false)}>Close</button></div>
            <dl>
              <dt>Drag from palette</dt><dd>create an instance (in lane mode: on the lane's domain)</dd>
              <dt>Drag port to port</dt><dd>connect; the transport is chosen from the board's legal ones</dd>
              <dt>Drag port to empty canvas</dt><dd>pick a matching component: instance, placement and link in one step</dd>
              <dt>Drag block into a lane</dt><dd>run it on that domain; links are rebound</dd>
              <dt>Shift + drag</dt><dd>box selection</dd>
              <dt>Ctrl+D / Ctrl+C / Ctrl+V</dt><dd>duplicate / copy / paste the selected blocks</dd>
              <dt>Del or Backspace</dt><dd>delete the selection</dd>
              <dt>Ctrl+Z / Ctrl+Shift+Z</dt><dd>undo / redo</dd>
              <dt>Ctrl+S</dt><dd>save the model file</dd>
              <dt>Ctrl+A, F, L, ?</dt><dd>select all, fit view, toggle lanes, this help</dd>
              <dt>Right-click</dt><dd>menu for a block, a link or the canvas</dd>
            </dl>
          </div>
        ) : null}
        <div className="toasts" aria-live="polite">
          {studio.toasts.map((t) => (
            <div key={t.id} className={`toast toast-${t.kind}`} data-testid="toast" role="status">
              <span>{t.text}</span>
              {t.action ? <button type="button" className="btn btn-small" data-testid="toast-action" onClick={() => { studio.dismissToast(t.id); t.action?.(); }}>{t.actionLabel}</button> : null}
              <button type="button" className="icon-btn plain" aria-label="Dismiss" onClick={() => studio.dismissToast(t.id)}>×</button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** Create an instance of a model or library component (one transaction). Returns its id, or "" when nothing was created. */
export function createInstance(studio: Studio, payload: { source: "model" | "library"; id: string }): string {
  let created = "";
  let conflicts: string[] = [];
  studio.edit((draft) => {
    let componentId = payload.id;
    if (payload.source === "library") {
      const entry = studio.session.library.find((e) => e.component.id === payload.id);
      if (!entry) return;
      const merged = mergeLibrary(draft, entry);
      componentId = merged.componentId;
      conflicts = merged.conflicts;
    } else if (!draft.components.some((c) => c.id === componentId)) {
      return;
    }
    created = addInstance(draft, componentId, studio.session.packs);
  });
  if (!created) return "";
  studio.select({ kind: "instance", id: created });
  if (conflicts.length > 0) studio.note("info", `Inserted ${payload.id} from the library with existing definitions`, conflicts);
  return created;
}

/** Palette double-click: create an instance at a free spot of the current layout. */
export function dropComponent(studio: Studio, payload: { source: "model" | "library"; id: string }): void {
  const created = createInstance(studio, payload);
  if (!created || studio.layoutMode === "lanes") return;      // lane mode computes a slot in the instance's lane
  const taken = Object.values(studio.layout.nodes);
  let spot = { x: 60, y: 60 };
  while (taken.some((p) => Math.abs(p.x - spot.x) < 40 && Math.abs(p.y - spot.y) < 40)) spot = { x: spot.x + 48, y: spot.y + 48 };
  studio.setNodePositions({ [created]: spot });
}
