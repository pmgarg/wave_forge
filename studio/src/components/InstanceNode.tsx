import { memo } from "react";
import { Handle, Position } from "@xyflow/react";
import type { NodeProps, Node } from "@xyflow/react";
import type { Component, Instance, Port, TargetKind } from "../types";

export interface InstanceNodeData extends Record<string, unknown> {
  instance: Instance;
  component: Component | undefined;
  domainId: string | null;
  domainKind: TargetKind | null;
  implementation: string | null;
  process: string | null;
  connected: string[];
  hasError: boolean;
}
export type InstanceFlowNode = Node<InstanceNodeData, "instance">;

function PortCell({ port, side, connected }: { port: Port | undefined; side: "left" | "right"; connected: boolean }) {
  if (!port) return <div className={`port port-${side} port-empty`} />;
  return (
    <div className={`port port-${side}` + (port.optional ? " port-optional" : "")} title={`${port.direction} ${port.interface}${port.optional ? " (optional)" : ""}`}>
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
  const { instance, component, domainId, domainKind, implementation, process, connected, hasError } = data;
  const provides = component?.ports.filter((p) => p.direction === "provides") ?? [];
  const uses = component?.ports.filter((p) => p.direction === "uses") ?? [];
  const rows = Math.max(provides.length, uses.length);
  const kind = component?.kind ?? "unknown";
  return (
    <div
      className={`node domain-${domainKind ?? "none"}` + (selected ? " selected" : "") + (hasError ? " has-error" : "")}
      data-testid={`node-${instance.id}`}
      data-domain={domainId ?? ""}
      data-domain-kind={domainKind ?? ""}
    >
      <div className="node-head">
        <span className="node-id">{instance.id}</span>
        <span className={`badge kind-${kind}`}>{kind}</span>
      </div>
      <div className="node-comp">{component ? component.id : `${instance.component} (unknown component)`}</div>
      {rows > 0 ? (
        <div className="node-ports">
          {Array.from({ length: rows }, (_, row) => (
            <div className="port-row" key={row}>
              <PortCell port={provides[row]} side="left" connected={!!provides[row] && connected.includes(provides[row].id)} />
              <PortCell port={uses[row]} side="right" connected={!!uses[row] && connected.includes(uses[row].id)} />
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
    </div>
  );
}

export const InstanceNode = memo(InstanceNodeView);
