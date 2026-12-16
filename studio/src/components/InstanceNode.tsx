import { memo } from "react";
import { Handle, Position } from "@xyflow/react";
import type { NodeProps, Node } from "@xyflow/react";
import { formatValue } from "./PropertyEditors";
import type { Component, ComponentKind, Instance, Port, PropertyValue, TargetKind } from "../types";

export interface InstanceNodeData extends Record<string, unknown> {
  instance: Instance;
  component: Component | undefined;
  domainId: string | null;
  domainKind: TargetKind | null;
  implementation: string | null;
  process: string | null;
  connected: string[];
  hasError: boolean;
  /** Message carried by each port's interface (shown on hover). */
  portMessages: Record<string, string>;
  /** State and property values of the last run, when they belong to the model as shown. */
  results: { state?: string; properties?: Record<string, PropertyValue> } | null;
}
export type InstanceFlowNode = Node<InstanceNodeData, "instance">;

export interface LaneNodeData extends Record<string, unknown> {
  domainId: string; kind: TargetKind | "none"; os: string; width: number; height: number; count: number;
}
export type LaneFlowNode = Node<LaneNodeData, "lane">;
export type StudioNode = InstanceFlowNode | LaneFlowNode;

export const KIND_LABEL: Record<string, string> = { linux: "Linux", rtos: "RTOS", fpga: "FPGA", baremetal: "Bare metal", none: "Not placed" };
const TARGETS: TargetKind[] = ["linux", "rtos", "baremetal", "fpga"];   // BAREMETAL

export function KindIcon({ kind }: { kind: ComponentKind | "unknown" }) {
  const paths: Record<string, string> = {
    // application: a window; device: a chip with pins; service: a gear-like ring
    application: "M2.5 3.5h11v9h-11z M2.5 6h11 M4.3 4.8h.01 M6 4.8h.01",
    device: "M4.5 4.5h7v7h-7z M6.5 2.5v2 M9.5 2.5v2 M6.5 11.5v2 M9.5 11.5v2 M2.5 6.5h2 M2.5 9.5h2 M11.5 6.5h2 M11.5 9.5h2",
    service: "M8 5.6a2.4 2.4 0 100 4.8 2.4 2.4 0 000-4.8z M8 2.3v1.6 M8 12.1v1.6 M2.3 8h1.6 M12.1 8h1.6 M4 4l1.1 1.1 M10.9 10.9L12 12 M4 12l1.1-1.1 M10.9 5.1L12 4",
    unknown: "M8 3v6 M8 11.5v.5",
  };
  return (
    <svg className={`kind-icon kind-icon-${kind}`} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <path d={paths[kind] ?? paths.unknown} fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function PortCell({ port, side, connected, message }: { port: Port | undefined; side: "left" | "right"; connected: boolean; message: string | undefined }) {
  if (!port) return <div className={`port port-${side} port-empty`} />;
  const tip = `${port.id}: ${port.direction} ${port.interface}` + (message ? `, message ${message}` : "") + (port.optional ? " (optional)" : "")
    + (connected ? "" : "\nDrag from the dot to another port, or onto empty canvas to pick a matching component.");
  return (
    <div className={`port port-${side}` + (port.optional ? " port-optional" : "")} title={tip}>
      <Handle
        id={port.id}
        type={side === "left" ? "target" : "source"}
        position={side === "left" ? Position.Left : Position.Right}
        className={"port-handle" + (connected ? " connected" : "")}
      />
      <span className="port-id">{port.id}</span>
      <span className="port-iface">{port.interface}</span>
    </div>
  );
}

function InstanceNodeView({ data, selected }: NodeProps<InstanceFlowNode>) {
  const { instance, component, domainId, domainKind, implementation, process, connected, hasError, portMessages, results } = data;
  const provides = component?.ports.filter((p) => p.direction === "provides") ?? [];
  const uses = component?.ports.filter((p) => p.direction === "uses") ?? [];
  const rows = Math.max(provides.length, uses.length);
  const kind = component?.kind ?? "unknown";
  const targets = new Set(component?.implementations.map((i) => i.target_kind));
  const status = component?.properties.filter((p) => p.access === "readonly") ?? [];
  return (
    <div
      className={`node domain-${domainKind ?? "none"}` + (selected ? " selected" : "") + (hasError ? " has-error" : "")}
      data-testid={`node-${instance.id}`}
      data-domain={domainId ?? ""}
      data-domain-kind={domainKind ?? ""}
    >
      <div className="node-head">
        <KindIcon kind={kind} />
        <span className="node-id">{instance.id}</span>
        <span className={`badge kind-${kind}`}>{kind}</span>
      </div>
      <div className="node-sub">
        <span className="node-comp">{component ? component.id : `${instance.component} (unknown component)`}</span>
        <span className="node-targets" title="Target kinds this component has an implementation for">
          {TARGETS.filter((t) => targets.has(t)).map((t) => (
            <span key={t} className={`target-chip target-${t}` + (t === domainKind ? " active" : "")}>{t}</span>
          ))}
        </span>
      </div>
      {rows > 0 ? (
        <div className="node-ports">
          {Array.from({ length: rows }, (_, row) => (
            <div className="port-row" key={row}>
              <PortCell port={provides[row]} side="left" connected={!!provides[row] && connected.includes(provides[row].id)} message={provides[row] && portMessages[provides[row].id]} />
              <PortCell port={uses[row]} side="right" connected={!!uses[row] && connected.includes(uses[row].id)} message={uses[row] && portMessages[uses[row].id]} />
            </div>
          ))}
        </div>
      ) : (
        <div className="node-noports">no ports</div>
      )}
      <div className="node-foot">
        {domainId ? (
          <>
            <span className="node-domain">{domainId}</span>
            <span className="node-impl">{implementation}</span>
            {process ? <span className="node-proc" title="process">{process}</span> : null}
          </>
        ) : (
          <span className="node-unplaced">not placed in this deployment</span>
        )}
      </div>
      {results ? (
        <div className="node-results" data-testid={`node-results-${instance.id}`} title="Values reported by the last run">
          <span className="result-state">{results.state ?? "?"}</span>
          {status.map((p) => (
            <span key={p.id} className="result-prop"><span className="result-key">{p.id}</span> {results.properties?.[p.id] === undefined ? "–" : formatValue(results.properties[p.id])}</span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export const InstanceNode = memo(InstanceNodeView);

function LaneNodeView({ data }: NodeProps<LaneFlowNode>) {
  return (
    <div className={`lane lane-${data.kind}`} style={{ width: data.width, height: data.height }} data-testid={`lane-${data.domainId || "none"}`}>
      <div className="lane-label">
        <span className="lane-kind">{KIND_LABEL[data.kind]}</span>
        {data.domainId ? <span className="lane-id">{data.domainId}{data.os && data.os !== "none" && data.os !== data.kind ? ` · ${data.os}` : ""}</span> : null}
        <span className="lane-count">{data.count} instance{data.count === 1 ? "" : "s"}</span>
        {data.domainId ? <span className="lane-hint">drag a block here to run it on {KIND_LABEL[data.kind]}</span> : null}
      </div>
    </div>
  );
}

export const LaneNode = memo(LaneNodeView);
