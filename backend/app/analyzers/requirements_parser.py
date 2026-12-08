
import re

from packaging.requirements import Requirement, InvalidRequirement
from packaging.utils import canonicalize_name


def parse_requirements_text(content: str):
    """
    Parse requirements.txt content and extract
    package names and version constraints.
    """

    dependencies = []
    errors = []
    unsupported_lines = []

    lines = content.splitlines()

    for line_number, raw_line in enumerate(lines, start=1):

        line = raw_line.strip()

        # Skip blank lines and comments
        if not line or line.startswith("#"):
            continue

        # Remove inline comments
        line = re.sub(r"\s+#.*$", "", line).strip()

        if not line:
            continue

        # Handle unsupported pip directives
        if line.startswith("-"):
            unsupported_lines.append({
                "line_number": line_number,
                "content": line,
                "reason": "Pip directives are not supported yet"
            })
            continue

        try:
            requirement = Requirement(line)

            dependency = {
                "package_name": requirement.name,
                "normalized_name": canonicalize_name(
                    requirement.name
                ),
                "version_constraint": str(
                    requirement.specifier
                ),
                "extras": list(requirement.extras),
                "environment_marker": (
                    str(requirement.marker)
                    if requirement.marker else None
                ),
                "direct_url": requirement.url,
                "line_number": line_number
            }

            dependencies.append(dependency)

        except InvalidRequirement as error:
            errors.append({
                "line_number": line_number,
                "content": line,
                "error": str(error)
            })

    return {
        "total_dependencies": len(dependencies),
        "dependencies": dependencies,
        "errors": errors,
        "unsupported_lines": unsupported_lines
    }
