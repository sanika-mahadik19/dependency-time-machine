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
    const nodeIds = new Set<string>();
    for (const n of nodes) {
      nodeIds.add(n.id);
      g.setNode(n.id, { width: 210, height: 64 });
    }
    const validEdges = edges.filter(
      (e) => nodeIds.has(e.child_node_id) && (!e.parent_node_id || nodeIds.has(e.parent_node_id))
    );
    for (const e of validEdges) {
      g.setEdge(e.parent_node_id || rootId, e.child_node_id);
    }
    dagre.layout(g);

    const rootPos = g.node(rootId) ?? { x: 75, y: 25 };
    const rfNodes: Node[] = [
      {
        id: rootId,
        position: {
          x: rootPos.x - 75,
          y: rootPos.y - 25,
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
      ...nodes.map((n, idx) => {
        const pos = g.node(n.id) ?? { x: 250, y: idx * 80 };
        const diffState = diffHighlight?.[n.name];
        let borderColor = n.is_direct ? "#38bdf8" : "#475569";
        const isGroupNode = n.dependency_scope && n.dependency_scope !== "runtime";
        if (isGroupNode) borderColor = "#a855f7";
        if (n.is_outdated) borderColor = "#f59e0b";
        if (n.vulnerability_count > 0) borderColor = "#f43f5e";
        if (diffState === "upgraded") borderColor = "#f59e0b";
        if (diffState === "downgraded") borderColor = "#c084fc";
        if (diffState === "added") borderColor = "#10b981";

        const scopeSuffix =
          isGroupNode && n.dependency_group ? ` [${n.dependency_group}]` : "";

        return {
          id: n.id,
          position: { x: pos.x - 105, y: pos.y - 32 },
          data: {
            label: `${n.name} ${n.resolved_version ? `@ ${n.resolved_version}` : n.specifier || ""}${scopeSuffix}${
              n.vulnerability_count > 0 ? ` (${n.vulnerability_count} OSV)` : ""
            }`,
          },
          style: {
            background: "#0f172a",
            color: "#e2e8f0",
            border: `${isGroupNode ? "2px dashed" : "2px solid"} ${borderColor}`,
            borderRadius: 10,
            padding: 10,
            width: 210,
            fontSize: 12,
          },
        };
      }),
    ];

    const rfEdges: Edge[] = validEdges.map((e) => ({
      id: e.id,
      source: e.parent_node_id || rootId,
      target: e.child_node_id,
      label: e.constraint_expr || undefined,
      style: {
        stroke: e.edge_type.startsWith("group")
          ? "#a855f7"
          : e.edge_type === "direct"
            ? "#38bdf8"
            : "#64748b",
        strokeDasharray: e.edge_type.startsWith("group") ? "5 4" : undefined,
      },
      labelStyle: { fill: "#94a3b8", fontSize: 10 },
    }));

    return { flowNodes: rfNodes, flowEdges: rfEdges };
  }, [nodes, edges, diffHighlight]);

  return (
    <div className="w-full min-w-0 space-y-2">
      <div className="h-[clamp(360px,68vh,680px)] min-h-[360px] max-h-[680px] w-full min-w-0 overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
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
      <p className="text-[11px] text-slate-500 dark:text-slate-400">
        Tip: Scroll to zoom, drag background to pan, and click any package node to inspect its version, vulnerabilities, and dependents.
      </p>
    </div>
  );
}
