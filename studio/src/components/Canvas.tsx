import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent } from "react";
import {
  Background, BackgroundVariant, Controls, MarkerType, Panel, ReactFlow, applyEdgeChanges, applyNodeChanges, useReactFlow,
} from "@xyflow/react";
import type { Connection as FlowConnection, EdgeChange, NodeChange, OnSelectionChangeParams } from "@xyflow/react";
import { useStudio } from "../studio";
import { addConnection, addInstance, autoLayout, canConnect, endpoint, mergeLibrary, messageOfConnection, removeConnection, removeInstance } from "../modelOps";
import { CLASS_COLOURS, ConnectionEdge } from "./ConnectionEdge";
import type { ConnectionFlowEdge } from "./ConnectionEdge";
import { InstanceNode } from "./InstanceNode";
import type { InstanceFlowNode } from "./InstanceNode";
import { resolvePath } from "../paths";
import type { LinkClass } from "../types";

export const DRAG_MIME = "application/x-waveforge-component";
const nodeTypes = { instance: InstanceNode };
const edgeTypes = { connection: ConnectionEdge };
const DELETE_KEYS = ["Backspace", "Delete"];

export function Canvas() {
  const studio = useStudio();
  const { model, layout, deployment, pack, selection, transports, diagnostics, diagnosticsModel } = studio;
  const flow = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);
  const [nodes, setNodes] = useState<InstanceFlowNode[]>([]);
  const [edges, setEdges] = useState<ConnectionFlowEdge[]>([]);

  const positions = useMemo(
    () => autoLayout(model.assembly.instances, model.assembly.connections, layout.nodes),
    [model.assembly.instances, model.assembly.connections, layout.nodes],
  );
  // An automatic position is computed once per node and then kept, so that later edits
  // (a deleted connection, say) never move the picture around.
  useEffect(() => {
    const missing = model.assembly.instances.filter((i) => !layout.nodes[i.id]);
    if (missing.length > 0) studio.adoptPositions(Object.fromEntries(missing.map((i) => [i.id, positions[i.id]])));
  }, [model.assembly.instances, layout.nodes, positions, studio.adoptPositions]);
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
      return model.assembly.instances.map((instance) => {
        const before = old.get(instance.id);
        const placement = deployment?.placements.find((p) => p.instance === instance.id);
        const domain = placement ? domains.get(placement.domain) : undefined;
        const connected = model.assembly.connections.flatMap((c) =>
          [c.from, c.to].filter((ref) => endpoint(ref)[0] === instance.id).map((ref) => endpoint(ref)[1]));
        const node: InstanceFlowNode = {
          ...(before ?? {}),
          id: instance.id,
          type: "instance",
          position: before?.dragging ? before.position : positions[instance.id],
          data: {
            instance,
            component: model.components.find((c) => c.id === instance.component),
            domainId: placement?.domain ?? null,
            domainKind: domain?.kind ?? null,
            implementation: placement?.implementation ?? null,
            process: placement?.process ?? null,
            connected,
            hasError: errorInstances.has(instance.id),
          },
        };
        return node;
      });
    });
  }, [model, deployment, pack, positions, errorInstances]);

  useEffect(() => {
    setEdges((previous) => {
      const old = new Map(previous.map((e) => [e.id, e]));
      const result: ConnectionFlowEdge[] = [];
      model.assembly.connections.forEach((conn, order) => {
        const [source, sourceHandle] = endpoint(conn.from);
        const [target, targetHandle] = endpoint(conn.to);
        const resolves = (inst: string, port: string, direction: string) => {
          const instance = model.assembly.instances.find((i) => i.id === inst);
          const comp = instance && model.components.find((c) => c.id === instance.component);
          return !!comp?.ports.some((p) => p.id === port && p.direction === direction);
        };
        if (!resolves(source, sourceHandle, "uses") || !resolves(target, targetHandle, "provides")) return;
        const binding = deployment?.bindings.find((b) => b.connection === conn.id);
        const info = transports?.deployment === deployment?.id ? transports?.connections[conn.id] : undefined;
        const chosen = info?.transports.find((t) => t.id === binding?.transport);
        const problem = binding && info ? (chosen ? (chosen.legal ? null : chosen.reason) : info.selected_reason ?? null) : null;
        const linkClass: LinkClass = conn.class;
        result.push({
          ...(old.get(conn.id) ?? {}),
          id: conn.id,
          type: "connection",
          source, sourceHandle, target, targetHandle,
          markerEnd: { type: MarkerType.ArrowClosed, color: CLASS_COLOURS[linkClass], width: 16, height: 16 },
          data: {
            linkClass,
            message: messageOfConnection(model, conn) ?? "",
            transport: binding?.transport ?? null,
            transportProblem: problem,
            order,
          },
        });
      });
      return result;
    });
  }, [model, deployment, transports]);

  // A selection made elsewhere (diagnostics, inspector) is mirrored onto the canvas.
  useEffect(() => {
    if (!selection) return;
    setNodes((previous) => {
      const wanted = (n: InstanceFlowNode) => selection.kind === "instance" && n.id === selection.id;
      if (selection.kind === "instance" && previous.some((n) => wanted(n) && n.selected)) return previous;
      return previous.map((n) => (!!n.selected === wanted(n) ? n : { ...n, selected: wanted(n) }));
    });
    setEdges((previous) => {
      const wanted = (e: ConnectionFlowEdge) => selection.kind === "connection" && e.id === selection.id;
      if (selection.kind === "connection" && previous.some((e) => wanted(e) && e.selected)) return previous;
      return previous.map((e) => (!!e.selected === wanted(e) ? e : { ...e, selected: wanted(e) }));
    });
  }, [selection]);

  const onNodesChange = useCallback((changes: NodeChange<InstanceFlowNode>[]) => {
    setNodes((previous) => applyNodeChanges(changes.filter((c) => c.type !== "remove"), previous));
  }, []);
  const onEdgesChange = useCallback((changes: EdgeChange<ConnectionFlowEdge>[]) => {
    setEdges((previous) => applyEdgeChanges(changes.filter((c) => c.type !== "remove"), previous));
  }, []);
  const onSelectionChange = useCallback(({ nodes: selectedNodes, edges: selectedEdges }: OnSelectionChangeParams) => {
    if (selectedNodes.length > 0) studio.select({ kind: "instance", id: selectedNodes[0].id });
    else if (selectedEdges.length > 0) studio.select({ kind: "connection", id: selectedEdges[0].id });
    else studio.select(null);
  }, [studio.select]);

  const onNodeDragStop = useCallback((_event: unknown, _node: InstanceFlowNode, dragged: InstanceFlowNode[]) => {
    const moved: Record<string, { x: number; y: number }> = {};
    for (const node of dragged) moved[node.id] = { x: node.position.x, y: node.position.y };
    // Freeze every automatic position as well, so one move does not re-flow the rest.
    studio.setNodePositions({ ...positions, ...moved });
  }, [positions, studio.setNodePositions]);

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

  const onDelete = useCallback(({ nodes: goneNodes, edges: goneEdges }: { nodes: InstanceFlowNode[]; edges: ConnectionFlowEdge[] }) => {
    studio.edit((draft) => {
      for (const edge of goneEdges) removeConnection(draft, edge.id);
      for (const node of goneNodes) removeInstance(draft, node.id);
    });
  }, [studio.edit]);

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
    dropComponent(studio, payload, { x: Math.round(position.x - 110), y: Math.round(position.y - 30) }, positions);
  }, [flow, studio, positions]);

  const fitted = useRef(false);
  useEffect(() => {
    if (fitted.current || nodes.length === 0 || !nodes.every((n) => n.measured?.width)) return;
    fitted.current = true;
    // Fit the nodes plus the room that return links need around and below them.
    const bounds = flow.getNodesBounds(nodes);
    void flow.fitBounds({ x: bounds.x - 48, y: bounds.y - 28, width: bounds.width + 96, height: bounds.height + 150 }, { padding: 0.02 });
  }, [nodes, flow]);

  const classesInUse = useMemo(() => new Set(model.assembly.connections.map((c) => c.class)), [model.assembly.connections]);
  const unplaced = deployment ? model.assembly.instances.filter((i) => !deployment.placements.some((p) => p.instance === i.id)).length : 0;

  return (
    <div className="canvas" ref={wrapper} onDragOver={onDragOver} onDrop={onDrop} data-testid="canvas">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onSelectionChange={onSelectionChange}
        onNodeDragStop={onNodeDragStop}
        onConnect={onConnect}
        onDelete={onDelete}
        isValidConnection={isValidConnection}
        deleteKeyCode={DELETE_KEYS}
        minZoom={0.3}
        maxZoom={1.5}
        connectionRadius={24}
        proOptions={{ hideAttribution: false }}
        nodesFocusable
        edgesFocusable
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#cbd5e1" />
        <Controls showInteractive={false} position="bottom-right" />
        <Panel position="top-left">
          <div className="legend" data-testid="legend">
            <div className="legend-title">
              {deployment ? <>Domains on <span className="mono">{deployment.board}</span></> : "No deployment"}
            </div>
            {(pack?.domains ?? []).map((domain) => (
              <div className="legend-row" key={domain.id} data-testid={`legend-domain-${domain.id}`}>
                <span className={`swatch domain-${domain.kind}`} />
                <span className="mono">{domain.id}</span>
                <span className="legend-note">{domain.kind}{domain.os && domain.os !== "none" && domain.os !== domain.kind ? ` · ${domain.os}` : ""}</span>
              </div>
            ))}
            {unplaced > 0 ? (
              <div className="legend-row"><span className="swatch domain-none" /><span className="legend-note">{unplaced} not placed</span></div>
            ) : null}
            {deployment && !pack ? <div className="legend-note">board pack '{deployment.board}' is not available</div> : null}
            <div className="legend-title legend-gap">Links</div>
            {(["data", "control", "event"] as LinkClass[]).filter((c) => classesInUse.has(c) || c === "data").map((linkClass) => (
              <div className="legend-row" key={linkClass}>
                <svg width="26" height="8" aria-hidden="true">
                  <line x1="0" y1="4" x2="26" y2="4" stroke={CLASS_COLOURS[linkClass]} strokeWidth="2" strokeDasharray={linkClass === "event" ? "6 4" : undefined} />
                </svg>
                <span className="legend-note">{linkClass}</span>
              </div>
            ))}
          </div>
        </Panel>
        {model.assembly.instances.length === 0 ? (
          <Panel position="top-center"><div className="canvas-hint">Drag a component from the palette to create an instance.</div></Panel>
        ) : null}
      </ReactFlow>
    </div>
  );
}

/** Create an instance of a model or library component at a canvas position (one transaction). */
export function dropComponent(
  studio: ReturnType<typeof useStudio>,
  payload: { source: "model" | "library"; id: string },
  position: { x: number; y: number } | null,
  currentPositions: Record<string, { x: number; y: number }>,
): void {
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
  if (!created) return;
  const taken = Object.values(currentPositions);
  let spot = position ?? { x: 60, y: 60 };
  if (!position) {
    while (taken.some((p) => Math.abs(p.x - spot.x) < 40 && Math.abs(p.y - spot.y) < 40)) spot = { x: spot.x + 48, y: spot.y + 48 };
  }
  studio.setNodePositions({ ...currentPositions, [created]: spot });
  studio.select({ kind: "instance", id: created });
  if (conflicts.length > 0) studio.note("info", `Inserted ${payload.id} from the library with existing definitions`, conflicts);
}
