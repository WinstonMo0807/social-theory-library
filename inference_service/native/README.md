# Mac candidate runtime (not deployed)

This directory owns the optional FastAPI → pinned oMLX bridge. PostgreSQL/Django
own actor scope, source versions, jobs and drafts. The existing ONNX service and
production configuration are retained. One gateway process admits two online
HTTP workflows and one background workflow; heavy backend dispatch is serial.
Background work yields between embedding batches and rerank microbatches.
Streaming keeps its slot until upstream closure; cancellation is cooperative.

## Prepared installation

Candidate root: `~/.local/share/stl/mac-intelligence-20261117`.
Python 3.12.16 arm64; `requirements.lock` contains the original 107-package
resolution, including the upstream VCS commits. The generation-only
`grammar-requirements.lock` overlays two hash-pinned wheels for this platform. Installation used `uv pip sync`
with the candidate Python. P6 started on 2026-11-17. The current isolated candidate run uses the fixed
oMLX 0.7.3/MLX Metal stack, Qwen3 embedding and reranker artifacts, and the
Qwen3.5 4B affine-q4 generation artifact. A small protocol receipt and a
background near-capacity receipt passed on 2026-11-21. The latter completed a
64,000-token prompt with a 65,536-token backend capacity and recorded the largest
completed prompt in `/health`. These receipts establish the candidate runtime
contract and capacity observation only. They do not establish scholarly
retrieval quality, attribution accuracy, or publication readiness.

Reproduce (substitute your Python/uv path):

```sh
uv venv --python /path/to/python3.12 /candidate/venv
uv pip sync inference_service/native/requirements.lock --python /candidate/venv/bin/python
uv pip install --python /candidate/venv/bin/python --no-deps --require-hashes -r inference_service/native/grammar-requirements.lock
/candidate/venv/bin/python inference_service/native/prepare.py --root /candidate --lock inference_service/native/requirements.lock
```

`prepare.py` fetches only fixed public revisions; verifies LFS SHA256 or Git
blob identity, byte sizes and local SHA256; saves role receipts and immutable
manifest outside Git. It checks free space before downloads. No model execution.
The default generation package is a community affine-q4 conversion. Its exact
conversion revision and bytes are verified; its unpublished conversion source
revision is **unknown**. The official source revision in the manifest is a
reference snapshot. Actual loaded precision/parameters belong in P6 observations,
not an invented claim in this manifest. 9B comparison must use a separate root
and sequential service lifecycle; `prepare.py --generation-size 9` prepares it.

## Explicit P6 start

A creates `lab/env.json`; read it through `scripts/mac_intelligence_lab.py exec`
without printing secrets. `STL_NATIVE_API_KEY` protects the gateway. The launcher
creates a separate in-memory backend key if `STL_OMLX_API_KEY` is absent.
Provide the measured stable non-AI system/business baseline in **bytes**.

```sh
/candidate/venv/bin/python inference_service/native/launch.py --root /candidate --system-baseline-bytes MEASURED_BYTES
```

The launcher binds oMLX `127.0.0.1:8092`, gateway `127.0.0.1:8093`; writes only
candidate state/logs; keeps offline mode; disables SSD prefix caching and HF
cache model discovery; pins context capacity 65,536, output default 1,024,
embedding batch 8 and backend concurrent requests 1. The candidate entry wrapper
sets scheduler prefill chunks to 256 tokens (pinned upstream default: 2,048),
without truncating the input or changing FP16 KV. Base dependencies remain unchanged; the separately recorded generation grammar
overlay uses the pinned upstream torch import shim and MLX mask implementation. Its process-memory ceiling
is `min(10 GiB, physical - baseline - 4 GiB)`. Admission additionally reads macOS
pressure, swap growth and `ri_phys_footprint` for backend/gateway. Missing probes
or baseline reject work. No LaunchAgent, global route, personal Hermes setting,
production index pointer or personal model is changed. Port mapping from a
container remains A's environment decision, never guessed by this adapter.

Ordinary online calls retain their 120-second adapter ceiling; Django's shorter
interactive budget remains separate. Only authenticated generation calls marked
`X-STL-Work-Class: background` use `STL_NATIVE_BACKGROUND_GENERATION_SECONDS`
(default 600, bounded to 120–600). Tokenization, embedding and reranking retain
their existing limits. Near-capacity acceptance uses this explicit background
class and records full elapsed time; it does not count as a hot-query latency pass.

The pinned backend's existing JSON/SSE heartbeats run every second in this
candidate. Active calls check system pressure, available memory, swap growth and
combined footprint on that cadence, and close their own upstream response when
a gate fails. Silent HTTP reads are bounded to 15 seconds. ASGI disconnects are
recorded before inner middleware consumes them; both streaming and non-streaming
calls release their slot on disconnect. No background retry is added. Real local
HTTP tests use a synthetic backend; full model acceptance after these changes is
still required. The old 120-second failure receipt remains unchanged.

## Callers and identity

- Django: existing `DISCOVERY_INFERENCE_URL/ALLOWED_HOSTS`, plus
  `STL_NATIVE_API_KEY`. Index requests add `background=true`; the client maps it
  to the background admission header. New native generations default activate=False.
- Hermes/C: `/v1/models`, `/v1/chat/completions` with model `Qwen3.5-4B-4bit`.
  Batch compilation sends `X-STL-Work-Class: background`; user queries omit it.
  Tools are forwarded to oMLX's fixed parser; this gateway never executes them.
- Existing embed/chunk/normalize/rerank routes carry `expected_artifact`; old
  artifacts route to the old loader or return an explicit unavailable/mismatch.
  Legacy deep endpoints remain. New native session ranking does not silently
  start a second legacy deep-model chain.
- `/count` counts evidence text with the generation tokenizer. Full generation
  uses upstream `/v1/tokenize` with chat/tools/template before dispatch, checks
  actual capacity and input+reserved output. 8K evidence is a separate bound.
- `/health` distinguishes verified files, completed inference, backend residency,
  fresh resource observation, declared backend capacity, and the largest completed prompt.
  Capacity verification requires a completed near-capacity request; preparation is not readiness.

## B → A/C integration

`retrieval.search.retrieve_channel` is the shared ordinary path used by sessions,
legacy Ask retrieval and MCP object search. It never generates. Stored session
`_request_budget` persists counters before model dispatch and survives retries.
`MAC_KNOWLEDGE_AUXILIARY_ENABLED` defaults False until C's ablation is accepted.

`retrieval.answer.answer(question, filters=..., access_statuses=...,
request_context=...)` is an explicit internal complex-answer entry. Consumers
must supply durable `persist_budget(state)`, `load_stage(name)`,
`save_stage(name, result)` and current task/scope callbacks. No new public or MCP
route was added by B. A/C own that consumer binding. Three generation stages are
reserved before dispatch, never repeated without a stored receipt; source
withdrawal invalidates the complete dependent claim. Assertions remain candidates.

## Unified acceptance (recorded, not approved; 2026-11-17)

```sh
/candidate/venv/bin/python -m unittest discover -s inference_service/native/tests
# In A's isolated Django database, along with relevant existing discovery tests:
pytest api/tests/test_mac_retrieval_budget_20261117.py api/tests/test_mac_index_receipt_20261117.py
/candidate/venv/bin/python inference_service/native/acceptance.py --manifest /candidate/manifest.json --output /candidate/acceptance-small.json
```

Then separately run near-capacity mode, stream/tool-call/Hermes integration,
small real-source indexing interruption and acknowledgment recovery, revocation
at model input/return/history, old artifact routing and index rollback, and
mixed-load pressure/swap/tail-latency observations. Test 4B/9B sequentially with
C's same tasks. Synthetic fixtures only establish protocol/numerical boundaries;
they do not establish retrieval quality, attribution accuracy or 50-user capacity.

Current evidence and failures are recorded in `docs/stl4/MAC_INTELLIGENCE_B_CHECKPOINT_20261117.md`.
The native pure tests currently pass (6 checks). A reports the new Django budget/receipt
tests pass and the existing 134-test comparison has no new failures after fixture updates
(117 passes, 17 failures reproduced at the base revision). These are separate from
real model, source-quality, and full Hermes acceptance.

The explicit research adapter reads `MAC_RESEARCH_EVIDENCE_TOKENS` (default 8000,
clamped to 1024–8000). A candidate process may choose 4000 while keeping whole
source slices; persisted `request_budget.evidence_pack` records the actual limit,
selected count and tokens. This does not change the 65,536 service capacity or
turn a failed 64K acceptance into a pass.

The current candidate gateway is intentionally running only on loopback at
8093, with its oMLX backend on 8092. Candidate state, keys, receipts and logs
remain under the candidate root. The candidate launcher does not install a
LaunchAgent, alter the production index pointer, or modify personal Hermes
settings. The near-capacity receipt is preserved at
`.runtime/services/native-acceptance-near-capacity.json` in the repository
workspace, while the immutable model manifest remains under the candidate root.


## Generation grammar continuation (2026-11-17)

The three saved compilation responses exhausted the candidate profile's 4,096
output tokens. That is an adjustable task budget, not a fixed model limit:
`prepare_chat` already accepts up to 8,192 and rejects actual prompt + reserved
output above 65,536. Changing the task profile must preserve old failures and
record the new output/timeout/identity; only complete stop plus the original
business schema can pass. Ordinary interactive and memory guards are unchanged.

The fixed backend logged JSON grammar unavailable. `json_object` previously
fell back to prompt injection; it did not guarantee syntax. The new adapter uses
oMLX's existing fail-closed `structured_outputs` path. The gateway preserves the original upstream JSON/schema instruction before
tokenization; grammar disables the backend fallback injection, so count and
generation use identical full messages. The candidate entry wrapper
compiles the complete JSON schema as a single-line grammar before sampling,
without indentation/newlines or changes to string contents. xgrammar 0.2.8's
generic containers use comma+space; the wrapper uses that consistent separator
for both explicit schemas and generic values. No generated response is repaired,
completed or reserialized by this code. Missing/failed grammar compilation rejects
the request. `json_object` constrains syntax only; `json_schema` also constrains
its supplied schema. Application provenance, references, attribution and semantic
validation are still mandatory. Tools-only turns retain the original Qwen tool
parser: this JSON grammar does not automatically constrain XML tool arguments.

The official Apache-2.0 xgrammar 0.2.8 / apache-tvm-ffi 0.1.11 CPython 3.12 arm64
wheels match the pinned upstream `_torch_stub` targets. Install the overlay with
`--no-deps --require-hashes`; no real torch computation is used by oMLX's
C++/numpy/MLX path. A generic `pip check` reports the deliberately unsatisfied
xgrammar torch metadata requirement; use the actual grammar/matcher tests and
runtime version checks for this upstream-supported packaging mode. Do not replace
this with an unrestricted dependency upgrade.

`runtime.generation_grammar` binds the overlay lock and implementation SHA.
Generation artifact and full manifest change; embedding/reranker artifact hashes
exclude only this generation-specific extension and remain identical. Existing
index snapshots remain immutable. New generation profiles/receipts explicitly
bind the new generation artifact while retaining their retrieval generation.
`launch.py` refuses a manifest lacking this extension. Archived original manifests
and failure receipts remain outside Git. Every new process requires fresh capacity
acceptance; installation or offline grammar tests do not satisfy it.

The `stl-compact-json-raw-v2` continuation validates the entire JSON output and
returns that text unchanged even when parsing or schema validation fails. The
pinned upstream parser can extract a nested array from an incomplete outer object;
that loses the failed prefix and is disabled in this candidate. No fence removal,
JSON completion, reserialization or finish-reason substitution is performed. A
`length` response remains an incomplete generation, regardless of HTTP status.

Private diagnostic observation is off by default. It requires both launch-time
`STL_NATIVE_TRACE_JSON=1` and a `trace-json.enabled` file in the candidate root.
Removing that marker disables further observation in the same process. It records
terminal scheduler token IDs/text, the server's received `output.text`, and text
before/after JSON validation under `generation-observations` (directories 0700,
files 0600). These are distinct boundaries: server text may already have been
processed by the engine; it is not the earliest model text. Observation does not
change responses, token budgets or finish reasons. Keep these local input-bearing
artifacts outside Git. Offline tests pass; each new runtime still needs its own
capacity and controlled replay evidence before any runtime claim.
