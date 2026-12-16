import { memo } from "react";
import { BaseEdge, EdgeLabelRenderer, getBezierPath, useInternalNode } from "@xyflow/react";
import type { Edge, EdgeProps } from "@xyflow/react";
import type { ConnectionCounters, InterfaceStyle, LinkClass } from "../types";

/** How a link is carried in the selected deployment: inside one process, between processes or domains, or over AXI to the FPGA. */
export type LinkKind = "local" | "ipc" | "axi" | "unbound";

export interface ConnectionEdgeData extends Record<string, unknown> {
  linkClass: LinkClass;
  linkKind: LinkKind;
  message: string;
  /** Interface style of the link; `twoWay` when at least one operation has a reply. */
  style: InterfaceStyle;
  twoWay: boolean;
  detail: string;
  transport: string | null;
  transportProblem: string | null;
  scope: string | null;
  order: number;
  counters: ConnectionCounters | null;
}
export type ConnectionFlowEdge = Edge<ConnectionEdgeData, "connection">;

export const KIND_COLOURS: Record<LinkKind, string> = { local: "#475569", ipc: "#1d4ed8", axi: "#15803d", unbound: "#b42318" };
export const KIND_WIDTH: Record<LinkKind, number> = { local: 1.6, ipc: 2.4, axi: 3.2, unbound: 1.6 };
/** How a link of each interface style is named on the canvas (XCVR2 hook: stream). */
const STYLE_TITLE: Record<InterfaceStyle, string> = { push: "Push", request_reply: "Request/reply", operations: "Operations", stream: "Stream" };
export const KIND_TEXT: Record<LinkKind, string> = {
  local: "in-process link", ipc: "link between processes or domains", axi: "AXI link to the FPGA", unbound: "no transport bound",
};
export const CLASS_DASH: Record<LinkClass, string | undefined> = { data: undefined, control: "9 3 2 3", event: "5 4" };

/**
 * A link that points backwards (its target is left of its source) is routed under both
 * nodes with square corners, so that return paths stay readable instead of crossing the boxes.
 */
function loopPath(sx: number, sy: number, tx: number, ty: number, floor: number): [string, number, number] {
  const out = 26;
  const r = 10;
  const x1 = sx + out;
  const x2 = tx - out;
  const path = [
    `M ${sx} ${sy}`, `L ${x1 - r} ${sy}`, `Q ${x1} ${sy} ${x1} ${sy + r}`,
    `L ${x1} ${floor - r}`, `Q ${x1} ${floor} ${x1 - r} ${floor}`,
    `L ${x2 + r} ${floor}`, `Q ${x2} ${floor} ${x2} ${floor - r}`,
    `L ${x2} ${ty + r}`, `Q ${x2} ${ty} ${x2 + r} ${ty}`, `L ${tx} ${ty}`,
  ].join(" ");
  return [path, (x1 + x2) / 2, floor];
}

function ConnectionEdgeView(props: EdgeProps<ConnectionFlowEdge>) {
  const { id, source, target, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, selected, markerEnd, markerStart } = props;
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);
  const linkClass = data?.linkClass ?? "data";
  const linkKind = data?.linkKind ?? "local";
  const counters = data?.counters ?? null;
  const lost = (counters?.dropped ?? 0) > 0;
  const colour = lost ? "#b42318" : KIND_COLOURS[linkKind];
  let path: string;
  let labelX: number;
  let labelY: number;
  if (targetX < sourceX + 40 && sourceNode && targetNode) {
    const bottom = (node: typeof sourceNode) => node.internals.positionAbsolute.y + (node.measured.height ?? 120);
    const floor = Math.max(bottom(sourceNode), bottom(targetNode)) + 34 + ((data?.order ?? 0) % 4) * 20;
    [path, labelX, labelY] = loopPath(sourceX, sourceY, targetX, targetY, floor);
  } else {
    [path, labelX, labelY] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  }
  const width = KIND_WIDTH[linkKind] + (selected ? 1 : 0);
  return (
    <>
      {linkKind === "axi" ? <path d={path} fill="none" stroke="#bbf7d0" strokeWidth={width + 4} strokeLinecap="round" className="edge-halo" /> : null}
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        markerStart={markerStart}
        interactionWidth={18}
        style={{ stroke: colour, strokeWidth: width, strokeDasharray: CLASS_DASH[linkClass] }}
      />
      <EdgeLabelRenderer>
        <div
          className={`edge-label class-${linkClass} kind-${linkKind}` + (selected ? " selected" : "") + (lost ? " lost" : "")}
          style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}
          data-testid={`edge-label-${id}`}
          data-link-kind={linkKind}
          data-style={data?.style ?? "push"}
          title={`${id}: ${KIND_TEXT[linkKind]}${data?.scope ? ` (${data.scope.replace(/_/g, " ")})` : ""}${data?.style && data.style !== "push" ? `. ${STYLE_TITLE[data.style]}: ${data.detail}` : ""}`}
        >
          {/* The style sits on its own line so a request/reply label stays narrow enough to fit between blocks. */}
          {data?.style && data.style !== "push" ? <span className="edge-style" title={data.detail}>{data.twoWay ? "\u21c4" : "\u2192"} {STYLE_TITLE[data.style].toLowerCase()}</span> : null}
          <span className="edge-line">
            <span className="edge-msg">{data?.message || "?"}</span>
            <span className="edge-class">{linkClass}</span>
          </span>
          {data?.transport ? (
            <span className={`edge-transport tr-${linkKind}` + (data.transportProblem ? " problem" : "")} title={data.transportProblem ?? `transport in the selected deployment: ${KIND_TEXT[linkKind]}`}>
              {data.transport}
            </span>
          ) : (
            <span className="edge-transport problem" title="no transport binding in the selected deployment">unbound</span>
          )}
          {counters ? (
            <span className="edge-counters" data-testid={`edge-counters-${id}`} title="Counters of the last run: sent / delivered, then dropped and deadline misses">
              <span className="edge-count-main">{counters.sent ?? 0} → {counters.delivered ?? 0}</span>
              <span className="edge-count-sub">
                <span className={lost ? "bad" : ""}>drop {counters.dropped ?? 0}</span>
                <span className={(counters.deadline_miss ?? 0) > 0 ? "bad" : ""}>miss {counters.deadline_miss ?? 0}</span>
              </span>
            </span>
          ) : null}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

export const ConnectionEdge = memo(ConnectionEdgeView);
