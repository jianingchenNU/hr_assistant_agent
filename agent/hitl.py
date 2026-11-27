"""Write gating — the confirm prompt loop.py calls for every tool not in
loop.READ_TOOLS (today: create/update/deactivate_employee). Declining makes
zero MCP calls; loop.py never invokes client.call_tool for a declined write.
"""

from __future__ import annotations

import sys
from typing import Awaitable, Callable


async def confirm(name: str, arguments: dict, *, auto_approve: bool) -> bool:
    if auto_approve:
        print(f"[hitl] auto-approved (danger: evals/--yes only): {name}({arguments})", file=sys.stderr)
        return True

    print(f"\n[hitl] Proposed write: {name}({arguments})", file=sys.stderr)
    answer = input("Approve this write? [y/N]: ").strip().lower()
    approved = answer in ("y", "yes")
    print("[hitl] Declined — no MCP call made." if not approved else "[hitl] Approved.", file=sys.stderr)
    return approved


def make_confirm_fn(auto_approve: bool) -> Callable[[str, dict], Awaitable[bool]]:
    async def _confirm(name: str, arguments: dict) -> bool:
        return await confirm(name, arguments, auto_approve=auto_approve)

    return _confirm
