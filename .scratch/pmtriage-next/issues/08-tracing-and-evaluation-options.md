# Tracing and evaluation options

Type: research
Stage: 2
Status: resolved

## Question

What are the options for recording model calls (tracing) and evaluating them for a Python service installed from apt on Ubuntu resolute? Compare plain JSONL / SQLite capture, OpenTelemetry GenAI conventions, MLflow, and what PydanticAI / Logfire offer; say what each needs installed and whether it is in the Ubuntu archive. Summarise what the hackathon material (`~/hacking/ai-hackathon/`, lessons 01-tracing and 02-evals, and the handover design input as read through findings §10) recommends, and what frontdesk does.

## Answer

Resolved 2026-11-09 by a research agent. Full findings with sources: branch
`research/tracing-and-evaluation-options`, commit `bf7c66c`, file
`.scratch/pmtriage-next/research/tracing-and-evaluation-options.md` (read with
`git show research/tracing-and-evaluation-options:.scratch/pmtriage-next/research/tracing-and-evaluation-options.md`).
The branch is never merged. This is a recommendation; adopting it is decided
in [Decision record and state store](03-decision-record-and-state-store.md)
and the stage-2 tickets.

- **Recommendation:** record model calls ourselves in the state store
  (SQLite) and write the first evaluation loop as our own small script. No
  tracing or evaluation framework in the service. Trade-off: no ready-made UI
  for browsing calls, and the schema is ours to maintain. A UI adds little
  while steps are tool-less (one call is one row).
- **Only two options fit an apt-only install on resolute:** our own
  SQLite/JSONL (stdlib, `python3-pydantic` 2.12.5) and the OpenTelemetry SDK
  (1.39.1, universe; needs a backend to receive spans). MLflow, PydanticAI,
  pydantic-evals, Logfire, promptfoo, Inspect, Langfuse and Phoenix are not
  in the archive.
- **Keep the door open:** name fields after the OpenTelemetry GenAI
  attributes where one exists, so a later export to MLflow, Langfuse or
  Logfire (all accept OTLP) is a column mapping. Those conventions are still
  marked "Development", so borrow names, not the storage format.
- **Record per decision, from the alpha:** item key and join keys, step name
  and schema version, verbatim input and its hash, a truncation flag, who
  filled the step and at which version, an outcome separate from the typed
  output, a reuse pointer when the hash matched. Labels go in a separate
  append-only table.
- **Record per model call, stage 2:** prompt template hash, full request and
  response, requested and served model, serving provider, response id,
  finish reason, tokens (including cache and reasoning), cost, latency, a
  call outcome distinct from the verdict.
- **OpenRouter:** usage and cost come back in every response. Requests are
  routed to a weighted-random provider unless pinned, so pin for
  evaluations. Structured output is supported for nearly all Anthropic
  entries; still validate with Pydantic. No Anthropic entry offers logprobs
  or `seed`, so replays of current Anthropic models are not deterministic.
- **Evaluation:** a gold set of 30-50 items per interpretation point, never used
  for tuning; differential replay on every change, reviewing only flipped
  decisions, after replaying the unchanged configuration to measure noise;
  counts per class, not percentages. Rule replay needs no model and can
  exercise the harness in the alpha. Late outcomes carry a source, and only
  some count as ground truth (`human_reviewed` does; `retry_passed`,
  `dep_migrated`, `superseded` do not). A small weekly random sample per
  output class is the only unbiased check on unattended decisions.
- **Would change it:** multi-turn tool-using steps (add OTel spans and a
  trace UI); a shared MLflow server already run by the team; choosing
  PydanticAI as step runner (moves the service to a venv or snap).
- **Not verified:** OpenRouter's retention of generation records, the full
  `openrouter_metadata` schema, Phoenix details, opencode's OpenTelemetry
  setting, whether `databricks-sdk` is in the archive.
