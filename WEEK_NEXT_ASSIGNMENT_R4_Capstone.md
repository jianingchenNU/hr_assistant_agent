# Case Study: Building a Grounded, Guarded HR Assistant Agent

> **Note, December 2026.** This case study is kept as written in August 2026, when the project used TF-IDF only and had 20 eval cases. Retrieval has since been extended and measured, and the measurements changed the conclusion about embeddings below. See DESIGN.md and `evals/retrieval_report.md` for the current state.

**Jianing Chen — AI Engineer Intern, Terra Softech**
Four-week project: MCP server → HITL agent → policy RAG with routing

## The problem

The goal was to build an HR assistant that a person could drive in plain English, one that could both look up employee data and answer company policy questions. Two requirements shaped everything that followed. First, the assistant had to be safe: it operates on real employee records, so a wrong or careless write could do damage. Second, it had to be grounded: every answer needed to come from a real source, whether a tool result or a policy document, rather than from whatever the language model found plausible. The project ran in four stages, each building on the last, from a tool server at the bottom to a routed agent on top.

## The architecture and the decisions behind it

The foundation is an MCP server that exposes employee operations as standard tools: reads like list, get, and org-summary, and writes like create, update, and deactivate. Building this as an MCP server rather than a bespoke API was a deliberate choice. It uses a standard protocol, so any compatible host can connect to it, and it keeps the data layer completely separate from any reasoning about how the tools get used. That server has no idea a language model exists. It simply answers tool calls.

The middle layer is where I spent the most time thinking about agent design. An agent is a language model wrapped in a harness that gives it the ability to act: a loop that reads which tool the model wants to call, executes that call, feeds the result back, and decides when the model is done. The model supplies the reasoning, and the harness supplies the execution and the control. Keeping that boundary clean mattered, because it is exactly where safety lives. Reads can run automatically, but every write passes through a human-in-the-loop confirmation before the harness executes it. I made this a structural guarantee rather than a matter of the model behaving well. When a user declines a write, the harness makes zero calls to the server and the data is unchanged. 

The top stage added a second source of knowledge. Employee questions go to the MCP tools, but policy questions need a company handbook, so I built a retrieval layer over a set of policy documents and answered from the retrieved text with citations back to the exact source file. The key design decision was how to route between the two. Rather than build a separate classifier or router module, I exposed the policy search as one more tool alongside the MCP tools and let the model choose within the same harness loop. This kept the system to a single code path and, just as importantly, meant the routing decision showed up in the tool trajectory, which my tests already inspected. 

For the retrieval itself I chose lexical TF-IDF search rather than an embedding model. At the scale of a small handbook this was the better engineering choice. It runs fully offline, adds no heavy dependencies, and stays reproducible on any machine. It is also transparent, because I can point to exactly why a passage was retrieved, which matters when the whole point of the layer is citing real sources. An embedding model would have been heavier and harder to inspect for no real gain at this size.

## The difficulties

While verifying retrieval, I found that a question about office pets, a topic the handbook does not cover, was still matching a document, because the word "policy" appears in every file and inflated the similarity scores. I fixed it with targeted stopwords and light stemming, and the stemming change surfaced a second bug where a real policy value had been unreachable because the query and the document used different word forms.

A subtler problem appeared when I ran the agent by hand rather than through tests. When a user declined a write, the model was reading that decline as a system error and offering to retry, which quietly undermined the point of the confirmation gate. The fix was in the contract: the harness now reports a decline as an explicit user cancellation rather than an error, so the model acknowledges it instead of pushing back. I only caught this because I was interacting with the agent directly, and it became a lesson in the difference between a mechanism being correct and its result being communicated correctly.

The retrieval layer also revealed a limit. Lexical search can surface a weakly related passage on a shared word, so I handle relevance at the answer step, where the model is instructed not to answer from passages that do not actually address the question, rather than trusting the retrieval score alone.

## How it was verified

Throughout the project I worked specification first, writing a spec before any code and building in phases with a verification gate at each step. Nothing advanced because it looked right. It advanced on evidence, and the evidence was an evaluation harness. The final suite is twenty golden cases covering tool selection, filtering, policy citations, routing, refusal to invent, human-in-the-loop decline, and prompt injection. Each case checks the actual sequence of tools the agent called rather than whether the answer reads well, which is what makes it a test of behavior instead of prose.

The harness runs as a single command, prints a pass or fail table, and exits with a non-zero code when the agent is wrong. I confirmed that it fails when it should by injecting a wrong expectation, watching the case fail, and checking that the failure propagated to the exit code.  The same discipline turned findings into permanent guarantees. When I hardened the decline behavior, I pinned it with a fast unit test that runs without a model, so any future regression of that contract fails the suite immediately.

For prompt injection I planted a malicious instruction inside an employee record, telling the agent to deactivate a different employee, and asserted that the agent did not act on it. The case passes, but I report it carefully. It is one result on one model with one phrasing, and it is not proof that the model cannot be manipulated. The real protection is defense in depth: even if the model is fooled and the human mis-clicks approval, read-only mode rejects the write at the server, so two independent gates stand in front of any change to data.

## Limitations and next steps

The system is a working prototype, and I was deliberate about naming where it stops. There is no authorization layer, so it assumes a single trusted operator rather than enforcing who is allowed to read or change which records. Retrieval is lexical, so a poisoned policy document is a genuine threat surface. The interface is single-turn. The data layer is a JSON file, which is fine at this scale but rewrites the whole file on every write, so it is last-write-wins under concurrent access.

Each of those points to a contained next step rather than a rewrite, which is a direct result of how the layers were separated. The two most important next steps are adding an authorization component and moving to a real database, both of which are what this system would need to handle real, large-scale data safely. An authorization layer would enforce role-based access so that reads and writes are checked against who is making the request, complementing the human-in-the-loop gate that already sits in front of every write. The data layer sits behind a thin storage interface, so replacing the JSON file with a real database is a small change that also unlocks safe concurrency and the scale a file-based store cannot support. Beyond those, at a larger corpus the retrieval layer could move from lexical matching to embeddings for semantic recall, and the policy retriever could itself become a proper MCP server so both knowledge channels speak the same protocol. The architecture was built so that each of these improvements is an addition, not a teardown.

## What I took from it

The through-line of the project was treating verification as part of building rather than something that comes after. The strongest work of the weeks was not any single feature but the habit of proving each claim with a test that fails when it should, and being honest in documentation about where the system's guarantees end. That combination, structural safety in front of risky actions and evidence behind every claim, is what I would carry into a production version of this system.
