# Tracing and evaluation options for pmtriage

Research for [ticket 08](../issues/08-tracing-and-evaluation-options.md).
Checked on 2026-11-09. Versions and archive status were looked up that day
(`rmadison`, PyPI, npm, the vendors' documentation); nothing here was run
against a model.

Model access assumed: **OpenRouter over HTTP with a dedicated API key** (an
OpenAI-compatible API), as the primary case. The `opencode` CLI with the
Copilot seat is covered as a secondary note in each answer.

## Recommendation

**Record model calls ourselves, in the state store, and build the first
evaluation loop as a small script of our own. Do not add a tracing or
evaluation framework to the service.**

- **Capture**: one row per decision and one row per model call, in SQLite
  (stdlib `sqlite3`), with the frozen input, the full request and the full
  raw response stored verbatim. Where OpenTelemetry's GenAI conventions
  already have a name for a field, use that name, so a later export is a
  column mapping and not a redesign.
- **Calls**: plain HTTP to OpenRouter with `python3-httpx` or
  `python3-openai`, both in the resolute archive. OpenRouter returns token
  usage, cost and a generation id in every response, so nothing has to be
  read back from another tool's database.
- **Evaluation**: a human-labelled gold set, differential replay on every
  prompt, model or rule change, and per-class counts. All three are a few
  hundred lines of Python over the capture tables. Build and use them in
  the alpha, on the rule-based fillers, before any model exists.

**Main trade-off**: no ready-made web UI for browsing calls, and the
schema and its upkeep are ours. For tool-less steps (one request, one typed
reply) a trace is a single row, so a UI adds little. That changes when
steps become multi-turn agents with tools.

**The earlier hypothesis holds**, with three refinements:

1. Prefer the **state store over JSONL** for these records. Labels attach
   later, replay joins on keys, and "do not re-ask when the snapshot hash is
   unchanged" is a lookup. JSONL stays as the export format.
2. **Name fields after the OTel GenAI attributes.** It costs nothing now and
   makes every tool below reachable later.
3. "Metrics later" applies to production rates. Per-class counts on the gold
   set are trivial and should exist from the first replay.

**What would change it**

| If | Then |
|---|---|
| Investigation steps with tools and many turns are built | Emit OpenTelemetry spans as well (the SDK is in the archive) and view them in a trace UI. The capture tables stay the source of truth. |
| The team already runs a shared MLflow server (medic does) | Export to it over OTLP for browsing and labelling. Still no MLflow in the service. |
| PydanticAI becomes the step runner | Its spans come for free, but it is not in the archive, so the service moves to a venv or snap. Decide that on PydanticAI's merits, not for tracing. |
| Calibrated probabilities are wanted | Pick a model that returns logprobs (no Anthropic model on OpenRouter does, see answer 2) and fill the `logprobs` field. |
| Access falls back to `opencode` only | Same design. Fewer fields can be filled (see the secondary notes). |

## Comparison

"Archive" means Ubuntu resolute (26.04). All packages named are in
`universe` unless stated.

| Option | What it is and gives | Needs installed / running | In the archive | OpenRouter HTTP | `opencode` CLI | Load our records into it later |
|---|---|---|---|---|---|---|
| **Own SQLite / JSONL** | Our tables. Replay, diff, scoring by our own scripts. No UI. | Python stdlib | Yes (`sqlite3`, `json`; `python3-pydantic` 2.12.5) | Yes | Yes | It is the source |
| **OpenTelemetry + GenAI conventions** | OpenTelemetry (OTel) is the standard for traces: a trace is a tree of spans, a span is one timed step with attributes. The GenAI conventions are the agreed `gen_ai.*` attribute names. Gives a portable format, not storage or a UI. | SDK in the service, plus a backend to receive spans | SDK yes: `python3-opentelemetry-api`, `-sdk`, `-exporter-otlp`, `-semantic-conventions` 1.39.1. Auto-instrumentation for the OpenAI client: no. | Yes, with spans we write by hand | Yes, by hand around the subprocess | Yes. Rows become spans with their original timestamps. |
| **MLflow 3.18** | Open-source ML tracking server. Since v3 it stores LLM traces, attaches labels ("assessments") and runs evaluations with code scorers or LLM judges. Web UI. | `mlflow server` with a SQL store (SQLite is enough). The hackathon notes it has no authentication. | No (`mlflow`, `mlflow-skinny`, `mlflow-tracing` all absent). Venv or the Workshop SDK. | Yes (`mlflow.openai.autolog()` patches the `openai` client for any compatible server) | Manual spans only | Yes. OTLP over HTTP at `/v1/traces` since 3.6, then labels through its API. |
| **Logfire** | Pydantic's hosted observability service, with an MIT SDK built on OTel. | SaaS account. Self-hosting is Enterprise-plan only and needs Kubernetes, PostgreSQL, object storage and Redis. | No | Yes | Manual spans only | Yes (OTLP) |
| **PydanticAI instrumentation** | PydanticAI is an agent framework from the Pydantic team (not Pydantic itself). It can emit OTel spans for each model request and tool call. | PydanticAI as the caller, plus an OTel backend | No (`pydantic-ai-slim` 2.66 and its dependencies `pydantic-graph`, `genai-prices`, `httpx2` are absent) | Yes (has an `openrouter` extra) | Does not apply | n/a (it is a producer) |
| **pydantic-evals** | Evaluation library: a `Dataset` of `Case`s (inputs, expected output, metadata), `Evaluator`s, a report. Datasets are YAML or JSON with a generated JSON Schema, typed with Pydantic models. | Library only. Logfire optional. | No. Depends on `pydantic-ai-slim` of the same version. Dev venv. | Yes (it evaluates a Python function) | Yes | Yes (cases from our rows) |
| **promptfoo 0.125** | Node command-line test runner: a YAML file of prompts, providers and assertions; pass/fail matrix and CI exit code. | Node >= 22.22 and npm | No (resolute has `nodejs` 22.22.1, but promptfoo itself is npm-only) | Yes | Yes, through a Python provider | Yes (tests from our rows) |
| **Inspect 0.3.288** | Evaluation framework from the UK AI Security Institute: tasks, solvers, scorers, a log viewer. Can drive external CLI agents. | Library with about 40 dependencies | No. Dev venv. | Yes | Yes | Yes (samples from our rows) |
| **Langfuse (self-hosted)** | Open-source LLM trace store and UI. | Two containers plus PostgreSQL, ClickHouse, Redis and S3-compatible storage | No | Yes | Manual spans only | Yes (OTLP over HTTP at `/api/public/otel`) |
| **Phoenix** | Arize's open-source trace UI, free to self-host. | A server process (details not verified) | No | Yes | Manual spans only | Likely (OTLP), not verified |
| **OpenRouter Broadcast** | An OpenRouter account setting that forwards a trace of each request to a destination (OTel collector, Langfuse, Datadog and others). | Nothing in the service; a destination somewhere | n/a | Yes | No | No. It only sees live calls. |

Three things in this table matter more than the rest:

- **Only the first two rows fit an apt-only install.** Everything else is a
  venv, a snap, containers or SaaS.
- **Every store accepts OTLP** (the OTel wire protocol). So recording now
  and choosing a UI later loses nothing, provided the fields are there.
- **The GenAI conventions are not stable.** Every attribute is marked
  "Development", the conventions moved to their own repository, and its
  schema URL is still "TODO". PydanticAI pins itself to version 1.37 of
  them and says they are "likely to change". Borrow the names; do not make
  the conventions the storage format.

## 1. What to record

Two records. The **decision** exists in the alpha. The **model call** is
added in stage 2 and points at a decision.

### Decision (alpha records all of this)

One row each time a judgement point is filled, whoever fills it.

| Field | Why |
|---|---|
| `decision_id`, `run_id`, `at` (UTC) | Identity. Labels and calls point here. |
| `source`, `version`, `series`, `case` | The item. A decision is not the item: the same item gets many decisions. |
| Join keys: arch, trigger, test run id, build id, bug ids | So an outcome found days later can be attached. Painful to add afterwards. |
| `step`, `step_schema_version` | Stable step name; decisions are only comparable within a step. |
| `input_json` (verbatim, after truncation) and `input_sha256` | The frozen snapshot. Store the content, not a URL: re-fetching gives different data. The hash drives "unchanged, do not re-decide". |
| `input_truncated` | A verdict on a cut log is a different thing. |
| `filler_kind` (`rule` / `human` / `model`), `filler_version` | Who decided. For a rule: rule id and package version or commit. |
| `outcome` (`ok` / `inconclusive:<why>` / `error:<why>`) | Kept apart from the verdict, so a failure can never be read as an answer. |
| `output_json` | The typed step output. |
| `reused_from` | Set when the hash matched an earlier decision and nothing was re-run. |
| `action_ref` | What the pipeline then did (op, dry-run or real, bug id). |

Labels live in a separate append-only table (answer 3), never as a column
that gets overwritten.

Canonicalise the JSON before hashing (sorted keys, fixed separators), or
equal inputs will hash differently.

### Model call (stage 2; one row per attempt)

| Field | OTel GenAI name, if any | Why |
|---|---|---|
| `call_id`, `decision_id`, `attempt` | | Retries are separate rows. |
| `origin` (`production` / `replay` / `gold`), `replay_of`, `experiment` | | Replays must never be mistaken for production decisions. |
| `prompt_id`, `prompt_sha` | | Hash of the template, not the filled prompt. Verdicts are comparable only within one. |
| `output_schema`, `output_schema_sha` | | The Pydantic class shown to the model. |
| `request_json` (full body) and `request_sha` | `gen_ai.system_instructions`, `gen_ai.input.messages` | Exactly what was sent. Replay re-sends this with one thing changed. |
| `backend`, client version | `gen_ai.provider.name` | `openrouter` or `opencode`. |
| `request_model`, parameters (max tokens, reasoning effort, `response_format`, provider preferences; temperature and seed where accepted) | `gen_ai.request.model`, `gen_ai.request.*` | |
| `response_json` (full body) | `gen_ai.output.messages` | Lets a parser change be re-checked offline with no model calls. |
| `response_id` | `gen_ai.response.id` | OpenRouter's `gen-…` id; key for its `/generation` lookup. |
| `response_model`, `served_by` | `gen_ai.response.model` | OpenRouter may answer with a different model or upstream than asked. |
| `finish_reason`, `native_finish_reason` | `gen_ai.response.finish_reasons` | `length` and `content_filter` are not verdicts. |
| Tokens: input, output, reasoning, cache read, cache write | `gen_ai.usage.input_tokens`, `.output_tokens`, `.reasoning.output_tokens`, `.cache_read.input_tokens`, `.cache_write.input_tokens` | |
| `cost`, `is_byok` | | OpenRouter reports cost per call. |
| `started_at`, `latency_ms` | span start and duration | |
| `call_outcome` (`ok` / `timeout` / `http_error:<code>` / `length` / `refused` / `unparseable:<why>` / `schema_invalid:<why>`) | `error.type` | Transport and parsing failures, separate from the verdict. |
| `parsed_json` | | The validated step output, or null. |
| `logprobs` | | Null today. Reserved (see answer 2). |

**Storage.** Keep `input_json`, `request_json` and `response_json` as
compressed blobs keyed by their hash, so the many repeats of the same
package share one copy. At hundreds of uploads a week this is small: even
1,000 calls a week at 20 KB each is about 1 GB a year before compression
(an estimate, not a measurement).

**Keep this apart from the metrics trail.** `metrics.py` deliberately
records no untrusted free text (journal #5), so that file stays small and
shareable. The capture store is the opposite by design. They are two
stores with two rules.

**What exists today.** `metrics.py` already records the pipeline commit, a
`parse` outcome separate from the op, and the deterministic-versus-model
count. `usage.py` reads tokens and cost back from opencode's own SQLite
file, which the OpenRouter response makes unnecessary. `corpus.py` already
has frozen inputs (`facts.yaml`, `builds.yaml`), a replayable expected
output (`expected.yaml`) and a human reference (`verdict.yaml`, present in
4 of 25 fixtures) with `compare_verdict()`. That is the gold set and the
scorer in embryo. What is missing is the per-decision row, the input hash,
and labels with a source.

**Secondary: through `opencode`.** The same rows, with gaps. opencode adds
its own system prompt, so `request_json` is incomplete; put the opencode
version and the generated agent config hash into `prompt_sha`. There is no
response id, no upstream provider and no native structured output, and the
model is the one configured, not one reported per call. Usage still comes
from `usage.py`.

## 2. The options, and what OpenRouter gives

The table above has the per-option facts. Notes that do not fit in it:

**What OpenRouter returns per call** (from its API documentation):

- `usage` is in every response with no extra parameter: prompt, completion
  and total tokens, `prompt_tokens_details.cached_tokens` (cache reads) and
  `cache_write_tokens`, `completion_tokens_details.reasoning_tokens`, `cost`
  in credits, `is_byok`.
- `id` is the generation id. `GET /api/v1/generation?id=…` returns more
  afterwards: `provider_name` (which upstream served it), `upstream_id`,
  native token counts, `cache_discount`, `latency`, `generation_time`,
  `total_cost`. It returns no prompt or reply text, and the page does not
  say how long records are kept. So it complements our capture and cannot
  replace it.
- `model` in the response may differ from the one requested.
  `finish_reason` is normalised; `native_finish_reason` is the provider's
  own.
- The upstream provider appears in the response under
  `openrouter_metadata`; I could not read that schema in full, so treat
  `/generation`'s `provider_name` as the reliable source.

**Routing affects comparability.** By default each request goes to a
provider picked at random, weighted by price and reliability. For an
evaluation, pin it: `provider.order` with one provider and
`allow_fallbacks: false`. Record `served_by` regardless.

**Structured outputs.** `response_format` with `type: json_schema` and
`strict: true`. Support is per endpoint, not per model, and some endpoints
treat the schema as a hint. `provider.require_parameters: true` restricts
routing to endpoints that honour it. In OpenRouter's public model list
today, 31 of 32 Anthropic entries, 97 of 98 OpenAI and 36 of 43 Google
entries list `structured_outputs`. Validate with the Pydantic class anyway
and keep `schema_invalid` as an outcome.

**Prompt caching.** For Anthropic it is opt-in (`cache_control`), with a
5-minute default lifetime (1 hour on request), a minimum prompt length of
1,024 to 4,096 tokens depending on the model, writes at 1.25x and reads at
0.1x. OpenAI, Gemini 2.5+, Grok, DeepSeek and others cache automatically.
OpenRouter keeps follow-up requests on the same provider to hit the cache,
but skips that when `provider.order` is set by hand. Both token counts are
in `usage`, so the capture record shows whether caching works.

**Logprobs** (a probability per output token, the raw material for a
calibrated confidence). `logprobs` and `top_logprobs` exist as parameters,
but in the model list no Anthropic entry supports them (0 of 32). Some
others do: 19 of 98 OpenAI entries, 4 of 43 Google, 10 of 10 xAI, 11 of 17
DeepSeek, 34 of 44 Qwen. So with OpenRouter the "decision model" route
parked in findings §10 is open for non-Anthropic models. That is a new
fact, not a reason to change the plan.

**Sampling controls.** No Anthropic entry lists `seed`, and only the older
ones (up to 4.6) list `temperature`. Replays of current Anthropic models
cannot be made deterministic, which shapes answer 3.

**OpenTelemetry in practice.** Useful as a vocabulary now and as an export
later. Running the SDK in the service only pays once there is a backend
someone looks at. The spec also defines a file exporter (OTLP as JSON
lines), still marked "Development"; our own tables are a better file
format for our purpose because they carry the item key and the snapshot.

**MLflow in practice.** Its label model is the best-designed part and worth
copying: a label is either an *expectation* (the right answer) or
*feedback* (was this run good), each with a source type (`HUMAN`,
`LLM_JUDGE`, `CODE`) and an override that keeps the original. The full
package pulls in Flask, pandas, NumPy, scikit-learn, pyarrow and
SQLAlchemy. The lighter `mlflow-tracing` needs the OTel packages, protobuf,
pydantic and `databricks-sdk`.

**opencode and tracing (secondary).** Third-party guides and opencode's
1.4.5 changelog describe an `experimental.openTelemetry` setting that
exports spans. The official configuration page I read does not list it, so
this is unverified.

**What the hackathon and frontdesk say.** The hackathon teaches MLflow for
tracing and promptfoo plus MLflow for evaluation, and its design-input
document says: capture from day one, design the metric before the first
prompt, differential replay first. Findings §10 keeps that and replaces
MLflow with our own records. Frontdesk keeps an append-only `audit.jsonl`
with a structured record per call (check, model, `prompt_sha`, `input_sha`,
result, tokens, cost), rejected MLflow for the same apt-only reason, and
deferred storing raw prompts and replies. pmtriage should not defer that.

## 3. Evaluation

### The first loop

**Gold set.** 30 to 50 items per judgement point where a person knows the
right output, spread across the output classes, not sampled at random (the
rare classes are the ones that matter). Each is a frozen step input plus
the expected typed output plus a note of the evidence. Never used to tune
a prompt. The corpus fixtures with `verdict.yaml` are the seed.

Journal #7 is the caution here: a reference verdict was wrong, and two
models disagreeing on identical facts is what exposed it. So store the
evidence with each gold label, keep label history, and treat a
disagreement as a prompt to re-check the label as well as the model.

**Differential replay.** On any change to a prompt, model, parser or
*rule*: re-run the stored inputs and review only the decisions that
changed, grouped by direction (`regression → flaky` is not the same risk
as `flaky → regression`). Needs no labels and works from about 100 rows.

Because current Anthropic models accept neither seed nor temperature,
first replay the *unchanged* configuration once to measure the noise
floor. A change that flips fewer decisions than a plain re-run does has
shown nothing.

Two cheaper variants fall out of the capture record:

- **Parser replay**: re-parse stored `response_json` with a changed parser.
  No model calls.
- **Rule replay**: re-run a changed rule over stored `input_json`. This is
  what `corpus --bless` does today for dispatch, and it means the harness
  is built and exercised in the alpha.

**Per-class counts.** A confusion matrix (rows: the right answer; columns:
what was chosen) per judgement point, and from it, per class, precision
(when it said X, how often was that right) and recall (of the real X, how
many it found). Pick one headline number per step from what a mistake
costs: for "is this a regression", missed regressions; for "file a bug",
wrongly filed bugs. With a few dozen labels, report counts ("2 of 11
regressions missed"), not percentages.

**Tooling.** None is required: `sqlite3`, `collections.Counter` and a text
or HTML report. `python3-sklearn` is in the archive if wanted.
pydantic-evals is a reasonable fit later, because its typed YAML datasets
match Pydantic step classes, but only in a developer venv, never as a
service dependency. promptfoo's strength is checking an agent's sequence
of tool calls, which a fixed pipeline of tool-less steps does not have.

Do not use a model to judge the same model family's verdicts. For the
free-text parts (bug body, root cause), keep human review.

### Labels that arrive later

A label is about a decision **on its snapshot**, not about the package.
Record outcomes as events in an append-only table:

`decision_id, value, source, is_ground_truth, at, by, note`

| Source | What happened | Ground truth for the verdict? |
|---|---|---|
| `human_reviewed` | A person checked the decision against its snapshot | Yes |
| `bug_invalidated` | A bug we filed was closed Invalid or as a duplicate we should have found | Yes, the decision was wrong |
| `fixed_by_upload` | A later upload fixed the reported failure | Supports the verdict |
| `retry_passed` | The test or build passed on retry | **No.** Retries pass because a dependency migrated or infrastructure recovered. Counting this as "flaky" rewards always answering "flaky". |
| `dep_migrated`, `superseded` | The world changed | No. It closes the item and says nothing about the verdict. |
| (none) | Nobody looked | Unlabelled. Valid replay input, not ground truth. |

Which sources count as ground truth is configuration per step, written
down once, and metrics use only those.

Unattended runs produce few human labels on their own, so plan a small,
regular review: every flipped decision before a change ships, every
filed bug that a human later closed, and a random sample from each output
class each week (ten is enough to start). The random sample is the only
unbiased estimate of how the service does on cases nobody complained
about.

## 4. Recommendation in full

1. **Alpha**: the decision table and the label table above, with frozen
   inputs by content hash. Rule fillers write the same rows a model will.
   Build rule replay and the gold set now.
2. **First model step**: add the model-call table. Call OpenRouter over
   HTTP with `httpx` or the `openai` client from the archive, request
   `json_schema` output, set `require_parameters`, pin the provider, and
   store request and response whole.
3. **Before each change**: noise-floor replay, then differential replay,
   then gold-set counts.
4. **Later, if wanted**: export to a UI over OTLP. The field names already
   line up.

The cost of this route is building and maintaining a few hundred lines of
our own tooling and living without a trace browser. The cost of the
alternative is a non-archive dependency in a service meant to install with
apt, in exchange for a UI over records that are one row each.

## Sources

Local:

- `~/hacking/handover/pmtriage/startriage-pinot-noir-findings.md` §8–10
- `~/hacking/ai-hackathon/`: `README.md`, `01-tracing/README.md`,
  `02-evals/README.md`,
  `handover/proposed-migration-triage-design-input.md`,
  `handover/frontdesk-llm-verdict-capture.md`
- `~/hacking/handover/frontdesk/frontdesk-llm-hardening-handover.md`
- `doc/design_journal.md` #4, #5, #7; `scripts/pmtriage_lib/metrics.py`,
  `usage.py`, `corpus.py`

Ubuntu archive: `rmadison -u ubuntu <package>`, 2026-11-09.

OpenTelemetry:

- GenAI conventions, moved notice: <https://opentelemetry.io/docs/specs/semconv/gen-ai/>
- New repository: <https://github.com/open-telemetry/semantic-conventions-genai>
- Inference span attributes and status: <https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/client-inference.md>
- Content capture rules: <https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md>
- File exporter: <https://opentelemetry.io/docs/specs/otel/protocol/file-exporter/>

MLflow:

- Tracing: <https://mlflow.org/docs/latest/genai/tracing/>
- OTLP ingestion: <https://mlflow.org/docs/latest/genai/tracing/opentelemetry/ingest/>
- Evaluation: <https://mlflow.org/docs/latest/genai/eval-monitor/>
- Feedback and assessments: <https://mlflow.org/docs/latest/genai/assessments/feedback/>
- Versions and dependencies: <https://pypi.org/project/mlflow/>, <https://pypi.org/project/mlflow-tracing/>

Pydantic:

- PydanticAI instrumentation: <https://pydantic.dev/docs/ai/integrations/logfire/>
- pydantic-evals: <https://pydantic.dev/docs/ai/evals/evals/>, <https://pydantic.dev/docs/ai/evals/how-to/dataset-management/>
- Logfire self-hosting: <https://pydantic.dev/docs/logfire/reference/self-hosted/overview/>
- Logfire with other backends: <https://pydantic.dev/docs/logfire/how-to-guides/alternative-backends/> (read through a search summary only)
- Versions: <https://pypi.org/project/pydantic-ai-slim/>, <https://pypi.org/project/pydantic-evals/>, <https://pypi.org/project/logfire/>

OpenRouter:

- Response and usage fields: <https://openrouter.ai/docs/api-reference/overview>, <https://openrouter.ai/docs/api-reference/chat-completion>
- Usage accounting: <https://openrouter.ai/docs/use-cases/usage-accounting>
- Generation lookup: <https://openrouter.ai/docs/api-reference/get-a-generation>
- Structured outputs: <https://openrouter.ai/docs/features/structured-outputs>
- Prompt caching: <https://openrouter.ai/docs/features/prompt-caching>
- Parameters: <https://openrouter.ai/docs/api-reference/parameters>
- Provider routing: <https://openrouter.ai/docs/features/provider-routing>
- Model list used for the support counts: <https://openrouter.ai/api/v1/models> (464 entries)
- Broadcast: <https://openrouter.ai/docs/guides/features/broadcast> (read through a search summary only)

Others:

- Inspect: <https://inspect.aisi.org.uk/>, <https://pypi.org/project/inspect-ai/>
- promptfoo: <https://www.promptfoo.dev/docs/providers/python/>, <https://registry.npmjs.org/promptfoo/latest>
- Langfuse: <https://langfuse.com/self-hosting>, <https://langfuse.com/integrations/native/opentelemetry>
- Phoenix: <https://arize.com/docs/phoenix/self-hosting>
- opencode configuration: <https://opencode.ai/docs/config/>

Not verified: Phoenix's storage and OTLP details; opencode's
`experimental.openTelemetry` setting; the full `openrouter_metadata`
schema; whether `databricks-sdk` (needed by `mlflow-tracing`) is in the
archive; OpenRouter's retention period for generation records.
