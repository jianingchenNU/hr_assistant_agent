"""README.md and CI must install the same version of the MCP server."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("workflow", ["ci.yml", "paid-eval.yml"])
def test_readme_clones_the_server_tag_the_workflows_use(workflow) -> None:
    ref = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))["env"]["MCP_SERVER_REF"]
    clones = re.findall(
        r"git clone (.*)https://github\.com/jianingchenNU/Employee-Management-MCP-Server\.git",
        (ROOT / "README.md").read_text(encoding="utf-8"),
    )
    assert [c.strip() for c in clones] == [f"--branch {ref}"]
