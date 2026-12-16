"use client";

import { useMemo } from "react";
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "dagre";
import type { DependencyEdgeDTO, PackageNodeDTO } from "@/lib/types";

export function DependencyCanvas({
  nodes,
  edges,
  diffHighlight,
  onSelectPackage,
}: {
  nodes: PackageNodeDTO[];
  edges: DependencyEdgeDTO[];
  diffHighlight?: Record<string, "added" | "upgraded" | "downgraded" | "removed">;
  onSelectPackage?: (pkg: PackageNodeDTO) => void;
}) {
  const { flowNodes, flowEdges } = useMemo(() => {
    const g = new dagre.graphlib.Graph();
    g.setDefaultEdgeLabel(() => ({}));
    g.setGraph({ rankdir: "LR", nodesep: 40, ranksep: 100 });

    const rootId = "__ROOT__";
    g.setNode(rootId, { width: 150, height: 50 });
    for (const n of nodes) {
      g.setNode(n.id, { width: 210, height: 64 });
    }
    for (const e of edges) {
      g.setEdge(e.parent_node_id || rootId, e.child_node_id);
    }
    dagre.layout(g);

    const rfNodes: Node[] = [
      {
        id: rootId,
        position: {
          x: g.node(rootId).x - 75,
          y: g.node(rootId).y - 25,
        },
        data: { label: "Application Root" },
        style: {
          background: "#1e293b",
          color: "#f8fafc",
          border: "1px solid #475569",
          borderRadius: 10,
          padding: 8,
          fontWeight: 600,
        },
      },
      ...nodes.map((n) => {
        const pos = g.node(n.id);
        const diffState = diffHighlight?.[n.name];
        let borderColor = n.is_direct ? "#38bdf8" : "#475569";
        if (n.is_outdated) borderColor = "#f59e0b";
        if (n.vulnerability_count > 0) borderColor = "#f43f5e";
        if (diffState === "upgraded") borderColor = "#f59e0b";
        if (diffState === "added") borderColor = "#10b981";

        return {
          id: n.id,
          position: { x: pos.x - 105, y: pos.y - 32 },
          data: {
            label: `${n.name} ${n.resolved_version ? `@ ${n.resolved_version}` : n.specifier || ""}${
              n.vulnerability_count > 0 ? ` (${n.vulnerability_count} OSV)` : ""
            }`,
          },
          style: {
            background: "#0f172a",
            color: "#e2e8f0",
            border: `2px solid ${borderColor}`,
            borderRadius: 10,
            padding: 10,
            width: 210,
            fontSize: 12,
          },
        };
      }),
    ];

    const rfEdges: Edge[] = edges.map((e) => ({
      id: e.id,
      source: e.parent_node_id || rootId,
      target: e.child_node_id,
      label: e.constraint_expr || undefined,
      style: { stroke: e.edge_type === "direct" ? "#38bdf8" : "#64748b" },
      labelStyle: { fill: "#94a3b8", fontSize: 10 },
    }));

    return { flowNodes: rfNodes, flowEdges: rfEdges };
  }, [nodes, edges, diffHighlight]);

  return (
    <div className="h-[560px] w-full rounded-xl border border-slate-800 bg-slate-950">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        fitView
        onNodeClick={(_, node) => {
          const matched = nodes.find((n) => n.id === node.id);
          if (matched && onSelectPackage) {
            onSelectPackage(matched);
          }
        }}
      >
        <Background color="#1e293b" gap={20} />
        <Controls />
        <MiniMap nodeColor="#38bdf8" maskColor="rgba(9,13,22,0.7)" />
      </ReactFlow>
    </div>
  );
}
