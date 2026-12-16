import { memo } from "react";
import { BaseEdge, EdgeLabelRenderer, getBezierPath, useInternalNode } from "@xyflow/react";
import type { Edge, EdgeProps } from "@xyflow/react";
import type { LinkClass } from "../types";

export interface ConnectionEdgeData extends Record<string, unknown> {
  linkClass: LinkClass;
  message: string;
  transport: string | null;
  transportProblem: string | null;
  order: number;
}
export type ConnectionFlowEdge = Edge<ConnectionEdgeData, "connection">;

export const CLASS_COLOURS: Record<LinkClass, string> = { data: "#334155", control: "#be185d", event: "#15803d" };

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
  const { id, source, target, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, selected, markerEnd } = props;
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);
  const linkClass = data?.linkClass ?? "data";
  const colour = CLASS_COLOURS[linkClass];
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
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        interactionWidth={18}
        style={{ stroke: colour, strokeWidth: selected ? 2.6 : 1.6, strokeDasharray: linkClass === "event" ? "6 4" : undefined }}
      />
      <EdgeLabelRenderer>
        <div
          className={`edge-label class-${linkClass}` + (selected ? " selected" : "")}
          style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}
          data-testid={`edge-label-${id}`}
        >
          <span className="edge-line">
            <span className="edge-msg">{data?.message || "?"}</span>
            <span className="edge-class">{linkClass}</span>
          </span>
          {data?.transport ? (
            <span className={"edge-transport" + (data.transportProblem ? " problem" : "")} title={data.transportProblem ?? "transport in the selected deployment"}>
              {data.transport}
            </span>
          ) : (
            <span className="edge-transport problem" title="no transport binding in the selected deployment">unbound</span>
          )}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

export const ConnectionEdge = memo(ConnectionEdgeView);
