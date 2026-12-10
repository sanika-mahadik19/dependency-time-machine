
import networkx as nx


def build_dependency_graph(
    parsed_result: dict,
    project_name: str = "my-project"
):
    """
    Build a directed graph from parsed direct dependencies.

    Project -> Package

    Transitive dependencies will be added in a later step
    after package metadata resolution.
    """

    graph = nx.DiGraph()

    # Create the root project node
    project_id = f"project:{project_name}"

    graph.add_node(
        project_id,
        label=project_name,
        node_type="project"
    )

    dependencies = parsed_result.get("dependencies", [])

    for dependency in dependencies:

        package_name = dependency["package_name"]
        normalized_name = dependency["normalized_name"]
        version_constraint = dependency["version_constraint"]

        package_id = f"package:{normalized_name}"

        # Add package node if it doesn't already exist
        if not graph.has_node(package_id):
            graph.add_node(
                package_id,
                label=package_name,
                node_type="package",
                version_constraint=version_constraint
            )

        # Add a directed edge from project to package
        if graph.has_edge(project_id, package_id):

            # Preserve repeated declarations
            graph.edges[project_id, package_id][
                "version_constraints"
            ].append(version_constraint)

            graph.edges[project_id, package_id][
                "source_lines"
            ].append(dependency["line_number"])

        else:
            graph.add_edge(
                project_id,
                package_id,
                relationship="direct",
                version_constraints=[version_constraint],
                source_lines=[dependency["line_number"]]
            )

    return graph


def get_graph_summary(graph: nx.DiGraph):
    """
    Convert the graph into a JSON-friendly summary.
    """

    nodes = []

    for node_id, attributes in graph.nodes(data=True):
        nodes.append({
            "id": node_id,
            **attributes
        })

    edges = []

    for source, target, attributes in graph.edges(data=True):
        edges.append({
            "source": source,
            "target": target,
            **attributes
        })

    return {
        "total_nodes": graph.number_of_nodes(),
        "total_edges": graph.number_of_edges(),
        "nodes": nodes,
        "edges": edges
    }
