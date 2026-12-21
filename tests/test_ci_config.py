"""README.md and CI must install the same version of the MCP server."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("workflow", ["ci.yml", "paid-eval.yml"])
def test_readme_checks_out_the_server_commit_the_workflows_use(workflow) -> None:
    ref = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))["env"]["MCP_SERVER_REF"]
    assert re.findall(r"^git checkout (\S+)$", (ROOT / "README.md").read_text(encoding="utf-8"), re.MULTILINE) == [ref]
