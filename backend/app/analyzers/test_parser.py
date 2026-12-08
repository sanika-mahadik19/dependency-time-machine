
from backend.app.analyzers.requirements_parser import (
    parse_requirements_text
)


sample_requirements = """
numpy==1.26.0
pandas>=2.0.0
requests==2.31.0

# This is a comment
invalid-package===
"""

result = parse_requirements_text(sample_requirements)

print("Total Dependencies:", result["total_dependencies"])

print("\nExtracted Dependencies:")

for dependency in result["dependencies"]:
    print(dependency)

print("\nErrors:")
for error in result["errors"]:
    print(error)
