"""One-off: did replacing the leaked prompt examples break policy_paraphrase_wfh?

Runs that one case N times with the prompt and grep_policies description as
they were on main (old) and as they are now (new), alternating, and records
what each policy tool returned to the model. 2 x N paid case runs.
"""

import asyncio
import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]

import litellm  # noqa: E402
import old_prompts  # noqa: E402

from agent import loop, rag  # noqa: E402
from agent.config import load_config  # noqa: E402
from evals import run_evals as ev  # noqa: E402

N = 10
CASE = "policy_paraphrase_wfh"
TARGET = "remote_work.md § 5. Equipment"

old_grep = copy.deepcopy(rag.GREP_POLICIES_TOOL_SPEC)
desc = old_grep["function"]["description"]
assert desc.count("'sabbatical'") == 1
old_grep["function"]["description"] = desc.replace("'sabbatical'", "'holiday'")
ARMS = {
    "old": (old_prompts.SYSTEM_PROMPT, [rag.SEARCH_POLICIES_TOOL_SPEC, old_grep]),
    "new": (loop.SYSTEM_PROMPT, [rag.SEARCH_POLICIES_TOOL_SPEC, rag.GREP_POLICIES_TOOL_SPEC]),
}
assert ARMS["old"][0] != ARMS["new"][0]

trace: list[dict] = []
usage = {"calls": 0, "in": 0, "out": 0, "llm_s": 0.0}

_search, _grep, _llm = rag.search_policies_tool_result, rag.grep_policies, litellm.acompletion


def search(query, *a, **k):
    r = _search(query, *a, **k)
    trace.append({"search": query, "coverage": r["coverage"], "top": [(x["citation"], x["score"]) for x in r["results"]]})
    return r


def grep(pattern, *a, **k):
    r = _grep(pattern, *a, **k)
    trace.append({"grep": pattern, "hits": [h["citation"] for h in r.get("hits", [])]})
    return r


async def llm(**k):
    t = time.perf_counter()
    r = await _llm(**k)
    usage["llm_s"] += time.perf_counter() - t
    usage["calls"] += 1
    usage["in"] += r.usage.prompt_tokens
    usage["out"] += r.usage.completion_tokens
    return r


rag.search_policies_tool_result, rag.grep_policies, litellm.acompletion = search, grep, llm


def main() -> None:
    config = load_config()
    case = next(c for c in ev._load_cases("dev") if c["id"] == CASE)
    index = rag.load_policy_index(config.policy_retriever)
    for q in ("WFH allowance work from home allowance", case["prompt"]):  # no LLM; the first is the query from the failed run
        res = rag.search(q, index)
        print("ABRANK " + json.dumps({"q": q, "coverage": res.coverage, "ranking": [(r.citation(), r.scores) for r in res.ranking]}, ensure_ascii=False), flush=True)
    rows = []
    for i in range(N):
        for arm, (prompt, specs) in ARMS.items():
            loop.SYSTEM_PROMPT, loop.POLICY_TOOL_SPECS = prompt, specs
            trace.clear()
            try:
                r = asyncio.run(ev._run_case(case, config, run_id=f"ab.{arm}.{i}"))
            except Exception as exc:  # an infrastructure error is not a result for either arm
                rows.append({"arm": arm, "i": i, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            else:
                seen = any(c == TARGET for t in trace for c, _ in t.get("top", []))
                rows.append({"arm": arm, "i": i, "passed": r.passed, "target_shown": seen, "trace": list(trace), "answer": r.final_answer})
            print("AB " + json.dumps(rows[-1], ensure_ascii=False), flush=True)
    for arm in ARMS:
        done = [r for r in rows if r["arm"] == arm and "error" not in r]
        print(f"ABSUM {arm}: passed {sum(r['passed'] for r in done)}/{len(done)}, right section shown to the model in {sum(r['target_shown'] for r in done)}/{len(done)}, errors {sum(r['arm'] == arm and 'error' in r for r in rows)}")
    print("ABUSAGE " + json.dumps(usage))


if __name__ == "__main__":
    main()
