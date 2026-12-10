
from backend.app.analyzers.requirements_parser import (
    parse_requirements_text
)

from backend.app.analyzers.dependency_graph import (
    build_dependency_graph,
    get_graph_summary
)


sample_requirements = """
fastapi==0.115.0
numpy==1.26.0
pandas>=2.0.0
requests==2.31.0
"""

# Step 1: Parse the requirements
parsed_result = parse_requirements_text(sample_requirements)

# Step 2: Build the dependency graph
graph = build_dependency_graph(
    parsed_result,
    project_name="dependency-time-machine"
)

# Step 3: Generate graph summary
summary = get_graph_summary(graph)

# Step 4: Display the results
print("Dependency Graph Results")

print("Total Nodes:", summary["total_nodes"])
print("Total Edges:", summary["total_edges"])

print("\nNodes:")

for node in summary["nodes"]:
    print(node)

print("\nEdges:")

for edge in summary["edges"]:
    print(edge)

# Step 5: Basic validation
assert summary["total_nodes"] == 5
assert summary["total_edges"] == 4

print("\nGraph test passed successfully!")
