"""Env loader — a frozen config object, loaded once at startup.

A gitignored `.env` (see `.env.example`) may supply values locally; real
process env vars always win if both are set (`load_dotenv` default).
"""

from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from . import embedding, rag

load_dotenv()

RUN_DATA_DIR = Path(__file__).resolve().parent.parent / "_run_data"


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    llm_model: str
    mcp_python: str
    mcp_server_cwd: str
    emp_mcp_data_path: str
    emp_mcp_audit_path: str
    emp_mcp_read_only: bool
    emp_mcp_debug: bool
    hitl_auto_approve: bool
    policy_retriever: str = rag.DEFAULT_RETRIEVER


def load_config() -> Config:
    missing = [
        name
        for name in ("MCP_PYTHON", "MCP_SERVER_CWD")
        if not os.environ.get(name)
    ]
    if missing:
        raise RuntimeError(
            f"Missing required env var(s): {', '.join(missing)}. "
            "Copy .env.example to .env and fill in absolute paths for the "
            "Employee MCP server's venv python.exe and repo root."
        )

    policy_retriever = os.environ.get("POLICY_RETRIEVER", rag.DEFAULT_RETRIEVER).strip().lower()
    try:
        rag.validate_retriever(policy_retriever)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if rag.needs_dense(policy_retriever):
        # Fail at startup with an install/download hint; never fall back to tfidf.
        try:
            embedding.ensure_dense_available()
        except embedding.DenseUnavailableError as exc:
            raise RuntimeError(f"POLICY_RETRIEVER={policy_retriever}: {exc}") from exc

    return Config(
        llm_model=os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        mcp_python=os.environ["MCP_PYTHON"],
        mcp_server_cwd=os.environ["MCP_SERVER_CWD"],
        emp_mcp_data_path=os.environ.get("EMP_MCP_DATA_PATH", "./_run_data/employees.json"),
        emp_mcp_audit_path=os.environ.get("EMP_MCP_AUDIT_PATH", "./_run_data/audit.log"),
        emp_mcp_read_only=_bool_env("EMP_MCP_READ_ONLY", True),
        emp_mcp_debug=_bool_env("EMP_MCP_DEBUG", False),
        hitl_auto_approve=_bool_env("HITL_AUTO_APPROVE", False),
        policy_retriever=policy_retriever,
    )


def prepare_isolated_data_copy(
    mcp_server_cwd: str, run_id: str | None = None, *, persist: bool = False
) -> Path:
    """Copy the MCP repo's clean employees.seed.json to a path under
    _run_data/, never touching the server's shared employees.json.

    Eval/dry-run callers pass an explicit run_id and leave persist=False, so
    each case always gets a fresh copy overwritten from seed — required for
    case-to-case isolation.

    The interactive CLI passes persist=True with a fixed run_id: if that
    destination file already exists, it's reused as-is (accumulated edits
    survive across cli.py invocations) instead of being reset from seed.
    Delete the file to go back to a clean seed copy.
    """
    seed = Path(mcp_server_cwd) / "data" / "employees.seed.json"
    if not seed.exists():
        raise FileNotFoundError(f"Seed dataset not found at {seed}")

    RUN_DATA_DIR.mkdir(parents=True, exist_ok=True)
    run_id = run_id or uuid.uuid4().hex[:8]
    dest = RUN_DATA_DIR / f"employees.{run_id}.json"
    if persist and dest.exists():
        return dest
    shutil.copy(seed, dest)
    return dest
