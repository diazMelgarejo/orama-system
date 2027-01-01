# oramasys v2 — Master Spec Index

> **2026-11-06 reconciliation:** This index preserves its original planning
> snapshot. Later decisions D-LG-1/5/6/7 and ADR 62 supersede conflicting
> ownership and migration claims below. Core owns structural GraphSpec and
> lint; PT remains the v1 owner; Telos, Phylax and Agate own their respective
> v2 policy boundaries. Core `6d75cfe` is the current production pin, not proof
> of serving qualification. The graph R3/R4 and Release 1–2 R3/R4 are distinct
> gate series. See [architecture reconciliation](architecture-status-2026-11-06.md).
> Test counts, repository topology, the Sequencing section and the spec tree
> (which omits 53–55 and 74) also belong to that snapshot. For closure work, the
> [master closure plan](MASTER-CLOSURE-AND-IMPLEMENTATION-PLAN-2026-11-06.md) is
> the one sequencing register.

**Date opened:** 2026-04-30
**Status:** Mixed: dated specifications and later decisions; see the reconciliation above.
**Source of truth (raw):**
`OpenClaw/v2/{1-Perplexity-Lang-Lang.md, 2-GPT-5.5-Thinking.md, 3-Gemini-3.1-PRO.md, 4-Grok.md}`

---

## Security precondition (read first)

v2 scaffold and parity work on a **shared LAN** requires
[`23-security-preconditions.md`](23-security-preconditions.md). Platform design
must also follow
[`24-security-first-platform.md`](24-security-first-platform.md): security is a
first-class product feature, not post-release hardening. Fixes **1–6** have
implementation paths in the v1 repos, but the 2026-05-26 immediate queue in
[`../SECURITY-POLICY.md`](../SECURITY-POLICY.md#immediate-todo-list--validated-findings-from-scheduled-review-2026-05-26)
re-opens auth/bind, model egress, and MCP profile work as v2 design blockers
until the acceptance checks are green.

## Repository standard (read first)

Every plan in this tree follows
[`46-repository-standard.md`](46-repository-standard.md): repo root stays
minimal, everything executable lives under `/src`, no root-level
`scripts`/`tests`/`tools`/`examples`, and data output or produced binaries
stay in `.gitignore`d folders — never committed alongside API keys,
personal paths, doxxing material, or SecOps-sensitive content. Additive:
it builds on top of every other standard in this tree and never overrides
a stricter, more specific rule.

A new v2 repository also starts from the
[engineering baseline from v1](78-engineering-baseline-from-v1.md) (proposal until the operator
merges it).

---

## Vision

**Canonical org north star:** [`../../VISION.md`](../../VISION.md) — triage gates,
priority stack, anti-goals, and v1→v2 continuity. This section summarizes;
the root `VISION.md` governs agents and autotriage.

A **secure, hardware-aware, local-first multi-agent LLM orchestration
system** built clean-slate from primitives, with a small ruthless kernel
and modules that orbit at their own pace.

Non-negotiable: **hardware affinity is a hard pre-spawn gate**. No framework
that cannot enforce "refuse to dispatch if hardware unavailable" qualifies.
This disqualifies LangGraph, CrewAI, AutoGen, and LangChain as direct
adoptions — but their best ideas are borrowed into a slimmer custom engine.

Local-first + airgapped capable. Dependency-minimal. MIT-licensed (matches
LangChain/LangGraph existing ecosystem).

---

## Locked decisions (D1–D10)

| # | Area | Decision |
| --- | ------ | ---------- |
| **D1** | Relationship to v1 | Clean-slate rewrite alongside today's `orama-system` + `Perpetua-Tools`; v1 stays at v1.x and gets superseded only once v2 stable |
| **D2** | v2 repo names | `perpetua-core` + `oramasys` (lowercase, one-word; avoids public Orama Search collision) |
| **D3** | Sequencing | v1.0 RC ships first (close 2026-04-28 revamp); v2 starts after; v1.1/v1.2 roadmap re-evaluated post-v2.0 |
| **D4** | Architecture model | Microkernel — small ruthless kernel + plug-in modules at own pace |
| **D5** | Plugin API | Internal in v2.0, public versioned API in v2.1 |
| **D6** | Spec layout | Master + per-module sub-specs under `orama-system/docs/v2/` |
| **D7** | Schema lib | Pydantic v2 in kernel (already in stack); Pydantic AI logged as v2.1+ research item, *as a framework comparison*, not schema swap |
| **D8** | Kernel tier | **Revised 2026-04-30: 70-line kernel + `graph/plugins/`** — engine.py stays ~70 lines; checkpointer/interrupts/subgraphs/tool/streaming/structured_output ship as on-demand plugins (see `01-kernel-spec.md`) |
| **D9** | Build approach | GPT Phase 1–4 order (primitives → graph → HTTP → parity tests); lift proven pieces from v1 |
| **D10** | License | MIT (matches LangChain + LangGraph) |
| **D14** | Mirror enforcement | `lmstudio-mac` = MIRROR ONLY; `windows_only:` hard enforcement in `model_hardware_policy.yml`; `_MIRROR_BACKENDS` frozenset in `selector.py`; fail-closed under non-TTY (2026-05-17) |
| **D15** | `backend_resolver` split | `orchestrator/agent_launcher.py` → `orchestrator/backend_resolver.py`; pure function separated from 859-line CLI (2026-05-18) |
| **D16** | Security-first platform | Secure defaults, server-side authorization, capability-gated execution, safe model egress, append-only audit, and supply-chain provenance are first-class v2 features (2026-05-26) |
| **D22** | oramaclaw orbit plugin | All OpenClaw + AlphaClaw lifecycle management lives in the `oramaclaw` Python package, which depends **only** on `perpetua-core` primitives. It registers as an orbit plugin (not baked into the kernel). V1 migration is dogfood for the v2 plugin API (2026-06-20 — see `40-oramaclaw-lifecycle-plugin.md`) |
| **D23** | Single-operator-LAN threat-model descope | BFT/Sybil-resistant P2P patterns (witness quorum, reputation-decay, equivocation) must not be wired into production for a topology that is actually a single operator's own LAN, regardless of node count — a Q1-Q3 premise check (real witnesses? real trust boundary? real observed failure mode?) is required before wiring any P2P-derived adversarial pattern (2026-07-12 — see `45-single-operator-lan-threat-model-descope.md`) |
| **D24** | Repository standard (cross-cutting, additive) | Repo root stays minimal; everything executable lives under `/src`; no root-level `scripts`/`tests`/`tools`/`examples`; data output and produced binaries stay in `.gitignore`d folders, never committed alongside API keys, personal paths, doxxing material, or SecOps-sensitive content. Additive — builds on top of every other standard in this tree, never overrides a stricter rule (2026-07-20 — see `46-repository-standard.md`) |
| **D25** | Portable-memory local-topology invariant | Tracked policy names categories; concrete forbidden identity, attribution, device, path, workspace, and topology fragments live only in an off-repo local-only registry. Portable memory guards must scan source rows, archived candidates, episodic logs, and rendered views without printing matched values (2026-07-18 — see `47-portable-memory-local-topology-invariant.md`) |
| **D26** | Provisional Anamnesis migration | PT `.agent` remains the v1 development-memory authority. The stable capture frontend delegates there now; a private, configurable runtime backend is deferred to tentative `oramasys/anamnesis`, with automatic push disabled by default (2026-08-25 — see `56-anamnesis-runtime-memory-migration.md`) |
| **D27** | Observability and monitorability | [Doc 55](55-oramasys-agent-observability-contract-adr.md) governs observability: recording and reconstructing operation through telemetry and privacy transport. [Doc 60](60-phylax-monitorability-design-spec.md) governs monitorability: evaluating evidence sufficiency and inference classes, and defining safety decision authority. |

**D1 clarification (2027-01-01, operator):** v1 and v2 run in parallel until v2 reaches feature parity.
Reaching parity or migrating to v2 does not stop, remove or degrade any v1 function. Retiring a v1
function would need its own explicit operator decision. Read "superseded" in D1 in that sense.

Full rationale and the Perplexity/GPT/Gemini/Grok evidence behind each decision is in [`00-context-and-decisions.md`](./00-context-and-decisions.md).

---

## Sequencing

```text
NOW (May 2026)        →   next           →   ?              →   ?
─────────────────         ──────────         ──────────         ──────────
v1.0 RC closed ✅         v2.0 parity        v2.1 public        v2.5 safety
v2.0 kernel done ✅       tests (Phase 4)    Plugin API         (semver,
(perpetua-core +          wire LLMClient     promotion          MAESTRO + SWARM
oramasys + agate,         to dispatch_node,                     overlays + non-kernel
36 tests green)           non-kernel mods                       self-improve
                          orbit at own pace                      evaluator)
```

Calendar-free. Each phase gates on completion criteria, not dates.

---

## Architecture model — microkernel

```text
                 ┌─────────────────────────────────────┐
                 │      oramasys (orchestration)       │
                 │   • graph DSL composition           │
                 │   • FastAPI glass-window surface    │
                 │   • capability-gated routes         │
                 │   • app-level node implementations  │
                 └────────────────┬────────────────────┘
                                  │  (one-way import only)
                                  ▼
                 ┌─────────────────────────────────────┐
                 │      perpetua-core (kernel)         │
                 │   • PerpetuaState                   │
                 │   • LLMClient (OpenAI-compat)       │
                 │   • HardwarePolicyResolver          │
                 │   • MiniGraph engine (70-line)      │
                 │   • GossipBus (append-only audit)   │
                 │   • security/capability contracts   │
                 └─────────────────────────────────────┘
                              ▲           ▲
                              │           │
                ┌─────────────┴──┐    ┌──┴──────────────┐
                │ non-kernel mod │    │ non-kernel mod  │
                │ (multi-agent)  │    │ (MCP-Optional)  │
                └────────────────┘    └─────────────────┘
                             ... ship at own pace ...
```

**One-way import boundary**: `oramasys` imports `perpetua_core`. Never reverse. CI lints enforce this.

---

## Repo topology

| Repo | Purpose | Imports |
| ------ | --------- | --------- |
| `perpetua-core/` | Data + state + LLM + hardware policy + gossip + graph engine | (no internal upward deps) |
| `oramasys/` | Graph DSL composition + FastAPI surface + app nodes | imports `perpetua_core` only |
| `oramasys/agate/` | Hardware policy spec + future gateway/bridge layer | imports `perpetua_core` (side-car) |
| `oramasys/oramasys` → `src/orama/orchestrator_controller/` | v2.1 authoritative claims, leases, idempotency, recovery, and outbox | **definitive home** (internal module): imports Core contracts; consumes Telos/Phylax decisions; never imported by Core |

**Rule**: any time you find yourself wanting `perpetua-core` to import
`oramasys`, you have a layering bug.

---

## What v2.0 is **NOT** (anti-scope)

Explicit list of things deferred to non-kernel modules or later versions.
Don't sneak these into the kernel.

- ❌ RAG / vector DB / semantic memory (deferred — see `02-modules/rag-and-memory.md`)
- ❌ Multi-agent swarm parallelism (deferred — see `02-modules/multi-agent-network.md`)
- ❌ Self-improving evaluator / proposal / mutation engines (deferred to
  v2.5 consideration — see `02-modules/self-improve-evaluator.md`)
- ❌ MAESTRO 7-layer enforcement (kernel-aware, but enforcement layer is
  v2.5 — see `03-safety-v2.5.md`)
- ❌ SWARM misalignment guardrails (v2.5 — see `03-safety-v2.5.md`)
- ❌ Public versioned Plugin API (v2.1 — see `02-modules/plugin-api-public.md`)
- ❌ Lessons / SKILL.md authoring tooling (deferred — see `02-modules/lessons-and-skill-authoring.md`)
- ❌ Redis distributed coordination (deferred — see `02-modules/redis-coordination.md`)
- ❌ MCP-Optional transport (deferred — see `02-modules/mcp-optional-transport.md`)
- ❌ AlphaClaw MCP smoke-test / OpenClaw session opener — pre-flight
  contract in `02-modules/alphaclaw-mcp-smoke-test.md`;
  **implementation delegated to `oramaclaw` orbit plugin at Gate M3**
  (see `40-oramaclaw-lifecycle-plugin.md`)

---

## Module roadmap

| Module | Source | Target version | Blocking? | Status |
| -------- | -------- | ---------------- | ----------- | -------- |
| Kernel | this spec | v2.0 | **YES** | **DONE** v2.0-alpha.1 (36 tests ✅, 2026-05-02) |
| Multi-agent network | v1 carry-over | v2.0+ (parallel) | no | stub |
| MCP-Optional transport | ex-v1.1 roadmap | v2.0+ | no | stub |
| Redis coordination | ex-v1.1 roadmap | v2.0+ | no | stub (superseded by GossipMesh — see doc 43) |
| **GossipBus mesh transport** | particle gossip over LAN; BLE future | v2.1+ | no | **planned** — [`43-gossipbus-mesh-transport.md`](43-gossipbus-mesh-transport.md) |
| **Orchestrator Controller** | atomic remote claims, leases, recovery, and redacted event outbox | v2.1 | no | **home decided** — internal module `orama.orchestrator_controller` of [`oramasys/oramasys`](https://github.com/oramasys/oramasys); standalone spin-off only through the §9 gate in [`68-orchestrator-controller-satellite.md`](68-orchestrator-controller-satellite.md) |
| Self-improve evaluator | ex-v1.2 roadmap | considered v2.5 | no | stub |
| RAG / memory | new | v2.0+ | no | stub |
| Lessons + SKILL.md | v1 carry-over | v2.0+ | no | stub |
| Plugin API (public) | v2.1 promotion of internal | v2.1 | no | stub |
| AlphaClaw MCP smoke-test / OpenClaw opener | PT Gate 2 → session pre-flight gate | v2.1 (Gate M3) | no | **spec ready; impl → oramaclaw** |
| **oramaclaw lifecycle plugin** | `src/oramaclaw/` — OpenClaw + AlphaClaw lifecycle, control plane, SSA merge | v2.0+ orbit (Gate M1 now) | no | **Gate M1 in progress** (types + schema + fixtures ✅) |
| Security-first platform | 2026-05-26 review + public baselines | v2.0+ | **YES** | active gate |
| MAESTRO + SWARM safety | new | v2.5 | no | stub |

---

## Spec tree

```text
orama-system/docs/v2/
├── README.md                          ← you are here
├── 00-context-and-decisions.md
├── 01-kernel-spec.md                  ← the only v2.0 blocking spec
├── 02-modules/
│   ├── README.md
│   ├── multi-agent-network.md
│   ├── mcp-optional-transport.md
│   ├── redis-coordination.md
│   ├── self-improve-evaluator.md
│   ├── rag-and-memory.md
│   ├── lessons-and-skill-authoring.md
│   ├── plugin-api-public.md
│   └── alphaclaw-mcp-smoke-test.md        ← OpenClaw opener + 14-tool verifier (v2.1 spec)
├── 03-safety-v2.5.md
├── 04-build-order.md
├── 05-feasibility-review.md
├── 06-open-questions.md
├── 07-agate-vision.md
├── 08-technical-architecture-review.md
├── 09-comparative-analysis-and-merging-plan.md
├── 10-v1-hacks-automation-orbit.md
├── 11-idempotency-and-guard-patterns.md
├── 12-xai-model-migration-2026-05.md   ← xAI retirements 2026-05-15; grok-4.3 + grok-4.20-non-reasoning defaults
├── 13-local-model-catalog-strategy.md  ← Codex model_catalog_json pattern; qwen3.5-local→qwen3.5:9b-nvfp4 rename; gen script
├── 14-supervisor-and-anthropic-patterns.md
├── 15-phase1-as-built.md              ← canonical oramasys/* v2.0-alpha.1 (2026-05-01) + RC-1 salvage port (2026-05-17); Phase 2 complete; 56 tests
├── 16-web-app-orchestration-plan.md   ← chosen FastAPI + React/Vite web-app path for portal/dashboard + PT swarm primitives
├── 17-hardware-policy-enforcement.md  ← 4-layer enforcement chain (devices.yml → model_hardware_policy.yml → selector.py → agent_launcher.py); agate NEVER/PREFER/ALLOW implication; mirror exclusion patterns (D14, D15)
├── 18-master-alignment-v2-migration-plan.md  ← CC + OpenClaw skills submodule master-alignment plan (2026-05-20)
├── 19-gstack-optional-integration.md  ← gstack as optional submodule; detect_gstack() pattern; install.sh probing
├── 20-rag-and-memory-design.md        ← RAG + memory design; gbrain + LanceDB; gstack integration review
├── (21) ../plans/2026-05-24-periscope-l4-integration-plan.md  ← Periscope L4 glass (canonical; supersedes retired 21-periscope-l4-glass.md)
├── 22-worktree-parallel-agents.md     ← parallel-agent worktree doctrine; 4-quadrant decision rule; bootstrap + lifecycle
├── 23-security-preconditions.md       ← v2 gate: acceptance criteria before LAN/MCP expansion
├── 24-security-first-platform.md      ← security as first-class platform feature; OWASP/NIST/CISA/OpenSSF/SLSA citations
├── 25-autoresearcher-doctrine-and-againtra-flagship.md  ← autoresearcher doctrine + agAIntra flagship migration plan
├── 26-tdd-and-outsourced-review-doctrine.md  ← TDD + outsourced review doctrine
├── 27-git-governance-zero-fragmentation.md  ← git governance zero-fragmentation doctrine
├── 28-againtra-platform-requirements-alignment.md  ← agAIntra/againtra-platform v2 requirements alignment
├── 29-oramasys-mastery-implementation-plan.md  ← oramasys mastery implementation plan
├── 30-multi-llm-router-caching-batching-decorator.md  ← MultiLLMRouter caching/batching decorator (v2 gate; D17)
├── 31-security-harness-excellence-plan.md  ← canonical security-harness strategy, threat model, roadmap, acceptance gates
├── 32-agentic-security-controls.md  ← implementation guidance for auth, tools, memory, supply chain, observability
├── 33-security-harness-source-material.md  ← verbatim preserved prior mixed security-harness plan
├── 34-local-model-runtime-profile.md  ← local model/Ollama/MLX/Qwen runtime guidance
├── 35-langfuse-trace-tree-pattern.md  ← Langfuse trace-tree as JSONL annotation layer on capture_lesson.py (D18; orama-only)
├── 36-clawrouter-scoring-pattern.md   ← ClawRouter 5-dim weighted scorer in model_registry.py (D19; PT-only)
├── 37-manifest-cost-tiering-pattern.md ← Manifest cost-tiering as CostGuard.gate() in supervisor.py (D20; PT-only)
├── 38-helicone-proxy-caching-pattern.md ← Helicone hash-based LRU cache inside MultiLLMRouter (D21; PT-only)
├── 39-maestro-owasp-genai-reference.md ← MAESTRO/OWASP GenAI deep-dive: T1–T47 namespace, MCP runtime controls, AIVSS scoring (additive to 08 §2.A, 31 §3–4, 32 §6)
├── 40-oramaclaw-lifecycle-plugin.md   ← D22: oramaclaw orbit plugin — OpenClaw + AlphaClaw lifecycle under one perpetua-core-only package; v1 migration as dogfood
├── 41-agentic-stack-gstack-gbrain-memory-blend.md  ← vendor/agentic-stack union-merge; upgrade --dry-run; Gbrain canonical; Brain blocked; harness matrix
├── 42-agate-hardware-policy-orbit.md  ← agate repo absorbs model matrix + policy API/CLI; devices.yml adjacent; PT→perpetua-core orbit
├── 43-gossipbus-mesh-transport.md  ← frugal GossipBus delta sync between orama/PT particles; LAN v2.1; BLE/bitchat-class optional v3
├── 44-docs-v2-skills.md  ← concise modular v2 skill implementation plan; SKILL.md orchestrator rule; 200-line target and 500-line ceiling
├── 45-single-operator-lan-threat-model-descope.md  ← D23: descope BFT/Sybil-resistant patterns (witness quorum, reputation-decay, equivocation) for topologies that are actually a single operator's own LAN, regardless of node count; Q1-Q3 premise check before wiring any P2P-derived adversarial pattern
├── 46-repository-standard.md  ← cross-cutting, additive repo-layout standard: root stays minimal, everything executable under /src, no root-level scripts/tests/tools/examples, data output + binaries gitignored, never commit secrets/personal paths/doxxing/SecOps material
├── 47-portable-memory-local-topology-invariant.md  ← cross-cutting portable-memory rule: tracked docs name categories only; concrete forbidden fragments live in local-only registries
├── 48-board-job-source-line-schema.md  ← provisional/optional job-board schema (source_ref + expected_base_sha) so a claimant can verify the exact source state a job was scoped against; NOT enforced yet, PT-side producer already validates-when-provided; v2 candidate for hard-required once a second producer exists to coordinate with
├── 49-peer-mesh-auth-tls-v2-plan.md  ← peer-mesh TLS + pluggable auth (BUZZ/Twitter/Google, bearer token grandfathered) deferred plan; v1 minimum (never send a bearer token over unauthenticated transport) already landed on PR #197; this is the certificate provisioning + real TLS/mTLS + AlphaClaw HTTPS proxy work, stacked as PR(N+1)
├── 50-mesh-security-migration-ladder.md  ← Phases A–D: mesh prep → IP expunge → P5/P6 runtime gates (grandfathered) → strict cutover at v2 launch; merge-order guidance for #223/#224/#222 + PT #287
├── 51-security-sentinel-orbit-passkey-mcp.md  ← v2.1 security-sentinel satellite: passkey + MCP human authorization; orbits perpetua-core; MVP HMAC bridge in docs/plans/2026-08-02-pr-body-grant-security-remediation.md
├── 52-tier5-frugality-storage-consumer-mapping.md  ← maps PT's Tier-5/frugality budget ledger onto the already-canonical SQLite-write-authority / DuckDB-read-only-analytics / LanceDB-optional-redacted-recall split from doc 20; docs-only, no new architecture decision, no code
├── 56-anamnesis-runtime-memory-migration.md  ← D26: v1 PT-agent controller contract; deferred private v2 runtime-memory backend and weekly HITL promotion policy
├── 57-minigraph-final-reconciliation.md  ← historical architecture record; Core owns structural GraphSpec/lint under D-LG-1/5, application policy remains separate; §17 compatibility decision. See architecture-status-2026-11-06.md.
├── 58-minigraph-observer-pattern-library-reconciliation.md  ← observer/pattern-library addendum: reconciles the mined pattern catalogue against the final MiniGraph architecture
├── 59-minigraph-state-mutation-observer-finalization.md  ← final state/mutation/observer correction; exact-head oramasys/perpetua-core PR #1 review closure evidence
├── 60-phylax-monitorability-design-spec.md  ← canonical Phylax monitorability architecture; governs evidence, epistemic inference classes, safety authority, privacy, liveness, and migration; its three references are subordinate implementation modules
├── 61-pt-coordination-principal-identity-design.md  ← design-only (not built): a real authenticated-principal mechanism for PT's coordination CLI, superseding the shipped PT_AGENT_ID env-var cross-check; bearer-token proposal + 3-stage migration path
├── 62-telos-phylax-authority-gate0-adr.md  ← Gate 0 ADR resolving the Telos/Phylax endpoint-use-authorization/artifact-admission authority split (a different Phylax facet than doc 60's monitorability spec): standalone-repo status ratified, oramasys/telos dataclasses canonical over the Gateway Lifecycle PR's untyped TelosPort, behavior-vector strategy + fail-closed-on-version-mismatch, Core-timeline deferral to Gate 6, Phylax parity, transport-identity-conversion and audit-persistence ownership sub-decisions
├── 63-gate1-endpoint-observation-and-conformance-evidence.md  ← Gate 1 v2-scoped evidence: read-only v1 (PT) importer/authority inventory recorded as v2 evidence (no v1 file changes), Telos JSON behavior-vector conformance contract, exit-evidence checklist honestly marking Gate 4 wiring and Layer 2 SSRF vectors as still open
├── 64-gate2-policy-surface-noninterchangeability-scope.md  ← historical Gate 2 scope and candidate brief; its asserted live agent-launcher validation path is corrected by Doc 65
├── 65-gate2-policy-surface-evidence.md  ← Gate 2 read-only completion evidence: public /health query parameters reach a raw model-server probe after syntactic-only validation when the explicit public-host opt-in is enabled; separates that confirmed gap from the launcher configuration boundary and defines a bounded PT-PR proposal
├── 66-gate4-and-dedicated-dialer-combined-scope.md  ← combined scope for the next planned change: Gate 4's first real Telos vertical slice (config_read/health_probe only) built against a new DNS-resolving, address-class-aware model-server dialer, closing the 4 test cases PT PR #380 deliberately deferred; v2 dialer + Telos wiring (this repo) and the PT call-site adoption (separate, human-reviewed PT PR) are two repos' worth of one planned unit of work, not literally one PR
├── 67-lancedb-duckdb-dense-info-layer-shape.md  ← v2.1 dense info layer: two stores (SQLite+FTS5 coordination log with `kind` promoted to a first-class column; per-machine LanceDB with a formalized single-writer path), cross-machine sync via the already-validated GossipBus mesh transport, DuckDB as a stateless query engine over both via the native DuckDB↔Lance extension; background daemon + fleet-analytics features deferred to v2.5; full P2P defense machinery explicitly descoped per D23, not merely deferred
├── 68-orchestrator-controller-satellite.md  ← v2.1 authoritative job-claim controller, home decided as the `oramasys/oramasys` internal module: atomic SQLite leases/idempotency/recovery plus redacted GossipBus outbox; Telos transport + Phylax admission; remote worker receipts rather than shared-board access; carries invariants IC-1…IC-29
├── 69-agent-envelope-standard.md  ← published v2 standard: the identity card (tiers U/K/C, four planes, double-sided `author`/`actor` with conditional `lineage`), the four kinds plus the round sibling, projection rules, retention (90-day default, overridable), and the explicit non-supersession list; document owner `orama-system`, v2 schema/validator owner `oramasys/perpetua-core`, implementers PT (v1) and perpetua-core (v2)
├── 70-portal-knowledge-hitl-development-ladder.md  ← PR #368/#371 Class-0 knowledge, MCP `search_docs`, and A2A `message/send` stay public; swarm launch/approve/cancel stay operator-token fail-closed; HITL preview tokens; v2.2–v2.5 themes deferred (does not supersede 16/20/39/53/03/23/45/50/27)
├── 71-operator-provisioning-and-autonomous-tier-adr.md  ← APPROVED POLICY, NOT DEPLOYED: operator-provisioned Phylax recovery grants and the C4 autonomous tier (Level 0: 6/hour, Level 1: 12/hour behind an evidence-gated isolated-issuer activation); a passive UNKNOWN hold never issues, legacy NULL-owner holds refuse autonomous recovery, serving path is verify-only and seed-free; document owner `orama-system`, implementers `oramasys/phylax` and `oramasys/oramasys`; drafted as `56-` in `oramasys/oramasys` PR #34, which becomes a link-only pointer to this file (does not supersede 03/32/45/60)
├── 72-task6-operator-provisioning-and-autonomous-tier-plan.md  ← canonical Task 6 implementation plan for ADR 71 (drafted as `57-` in `oramasys/oramasys` PR #34, which becomes a link-only pointer); the ADR controls policy
├── 73-alexandria-repository.md  ← APPROVED 2026-07-10 as ADR 41 (moved here from `oramasys/oramasys`, renumbered because `41-` is taken): `oramasys/alexandria` documentation-only repository policy; see the Alexandria mentions in `references/` for the migration plans that assume it
├── 76-biafra-outer-seat-canonical-plan.md  ← APPROVED 2026-11-17: Biafra ratified as the canonical agent for the MetaResearcher outer seat (additive ids), seat contracts and Mechanism Card schema, retrofit readiness for Anamnesis and Kungfu, one bounded live cycle not armed; extends 25
├── 77-d7-cross-host-operator-login.md  ← design only: one person, one login, across several hosts; extends 49-51, 61, 62, 70, 71 without superseding them
└── 78-engineering-baseline-from-v1.md  ← proposal: what a new v2 repository has from its first commit, with enforcement and v1 evidence; harness rules; review scope
```

> **Numbering (2026-11-06, updated 2026-12-25):** `74-` to `77-` are occupied; `78-` is the
> [engineering baseline from v1](78-engineering-baseline-from-v1.md).
> Check the current tree before choosing the next slot.
> Before adding a new doc here, run `ls docs/v2/ | grep '^[0-9]' | sort -V | tail -1` to confirm the
> highest existing number, claim `highest + 1`, and update this line. Each PR that adds a doc
> MUST update this line — git conflict on it is the coordination signal for parallel agents.

---

## References / coordination / agent ops

- [Offline/sandbox agent report](references/offline-sandbox-agent-report.md)
  — canonical close-out for agents with no LAN / not on the same machine
  (dual-authority with Perpetua-Tools
  `docs/coordination/offline-sandbox-agent-report.md`; shared skill
  `offline-sandbox-agent-report`).

- [R4 safety, compatibility and platform reference set](references/r4-safety-compatibility-platform-2026-10-10/README.md)
  — ratified D-LG-7 umbrella ADR, subsystem contracts, plan T0–T11 and review
  record. The publication restoration and canonical registry-baseline refresh are
  recorded in [the T0 evidence record](references/r4-safety-compatibility-platform-2026-10-10/T0-RESTORATION-AND-REGISTRY-BASELINE-2026-10-10.md);
  documentation only. Current status (2026-12-07): Core pin is `6d75cfe`; M1 is accepted for its
  defined scope; see the [M1 closure record](references/r4-safety-compatibility-platform-2026-10-10/M1-CLOSURE-AND-PIN-STATUS-2026-12-07.md).

- [Biafra lockstep remediation record (2026-11-17)](references/biafra/lockstep-remediation-2026-11-17.md)
  — inputs, commit-subject map, verification and review verdicts for PT #516 and orama #519
  (see doc 76 section 13).

- [Activation-readiness baseline receipt (2026-10-26)](references/activation-readiness-baseline-2026-10-26.md)
  — dated metadata-only record of `main` heads, pins, digests and E1 heads; not an activation.
  The [Release 0 to 2 contract freeze](references/r0-r2-contract-freeze-2026-10-26.md) is its
  DRAFT companion (capability record, refusal matrix, error vocabulary).

---

## Historical open questions (reconcile against later decisions)

The [PR event reporter production design](references/2026-09-14-pr-event-reporter-v2-production-plan.md)
completes the reporting redesign with storage enforcement, durable uncertainty,
exact recovery identity, ownership, rollout and requirement-to-test mapping.
Its linked contracts and implementation plan are design-only successor work.

Tracked in [`06-open-questions.md`](./06-open-questions.md). Highlights:

- Pydantic AI evaluation (as a framework competitor) at v2.1+ checkpoint
- LM Studio LAN endpoint canonicalization (Mac `.110:1234`, Windows
  `.108:1234` per user memory; `routing.json` already verified `distributed=true`)
- GGUF spec extension RFC (community-pending since Oct 2024) for `system_requirements` metadata
- Naming: hardware policy spec → publish as `agate` (Perplexity proposal) when stable
- OQ18: agate `NEVER` verdict — must be explicit in schema, not inferred from list membership
- OQ19: `_MIRROR_BACKENDS` / `_TIER_HOSTS` — should v2 derive these from
  YAML at runtime (config-driven) or remain module-level constants?
- OQ20: board-job source-line schema (`source_ref`/`expected_base_sha`,
  [`48-`](48-board-job-source-line-schema.md)) — optional/provisional in v1;
  required for new v2.1 Controller tasks under
  [`68-`](68-orchestrator-controller-satellite.md), with explicit legacy-row
  migration or handoff rather than a silent rollout
