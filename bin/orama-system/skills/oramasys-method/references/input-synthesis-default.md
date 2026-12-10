# Input Synthesis — the default for every oramasys run that carries inputs

**Companion to:** [fragment-synthesis.md](fragment-synthesis.md) (several partial fixes, one failure)
and [integrative-merge.md](integrative-merge.md) (synthesize, never amputate).
**Trigger (default, no keyword needed):** the request supplies input files, pasted texts, plans,
handoffs or reviews, or asks to analyze, compare, harmonize or synthesize them. Small factual
lookups (AFRP Type A), small Type B work (Mode 1, no subagents), and one-file trivial edits keep
their direct / inline path.

## The standing directive

Unless the operator narrows it, treat every such request as:

> Review the durability and elegance of the following input files or texts (and reviews) for the
> best solution. Improve it at its weakest, give the best possible interpretation of its best
> intentions, and be creative in implementing them better. Use subagents to finish all of it in
> parallel — except small Type B work, which stays inline (Mode 1, no subagents).

"Just review", "no subagents", "inline" or "plan only" from the operator narrows it. Silence does not.

## Subagent model by harness

| Harness | Parallel subagents | Orchestrator |
| --- | --- | --- |
| Anthropic Claude (Claude Code, Cowork) | Sonnet 5.5, medium effort (`claude-sonnet-5-5`), via the Agent tool | The session model |
| OpenAI ChatGPT / Codex | GPT-5.6 Terra, medium (`gpt-5.6-terra`) | The session model |
| Google Antigravity | Gemini 4 Hydrogen, medium | The session model |
| Any other harness | Its medium tier per `docs/standards/model-governance.md` | The session model |

Never escalate a subagent to Opus, Fable or Sol automatically; those stay operator-gated.
On Claude Code the `Workflow` tool keeps its own opt-in; this directive authorizes Agent-tool
subagents only. Default to at most five in flight.

## The protocol (eight steps)

1. **Read every input in full, then its primary sources.** If an input summarizes something live
   (review threads, CI, a branch head), fetch the live text. Note each input's date against the
   current heads; a review written before the last push is partly stale.
2. **Steelman, then find the weakest point.** Per input: what it gets right, its weakest claim,
   and the evidence. One table, one row per input. A weakness is a fact, such as a missing
   owner, a wrong claim or untestable scope, not a matter of taste.
3. **Synthesize on the strengths.** Take each input's best idea and repair the weak spots. Write a
   dedup map, because several findings often name one defect. Name one mechanism wherever several
   findings share a root cause. Record what you deliberately defer and why.
4. **Decompose by file ownership.** Every file has exactly one work package. Where packages meet,
   write the interface contract (flag, function signature, file format) before any agent starts.
   Overlapping ownership is the main way parallel work fails.
5. **Brief once, dispatch in parallel.** Write one common brief: workspace rules, red→green TDD,
   edit-and-proof-before-test, privacy rules and the report format. Give each package its own
   isolated checkout. Subagents never stage, commit or push. Dispatch implementation only when
   the operator authorized code changes; an analysis/compare/harmonize request stays read-only
   (verdict table, dedup map, package contracts — no edits, commits or pushes).
6. **Verify every report yourself.** Re-run the agent's green command when the package added or
   changed tests: copy those tests onto the starting code and confirm they fail there. When a
   package has no new tests (documentation-only, config-only, or review-only), verify by
   re-reading the edited paths against the acceptance notes and probing one behavior by hand
   instead. An agent's claim is evidence to check, not a result.
7. **Integrate as the single committer (authorized work only).** When step 5 authorized
   implementation: commit one package at a time, sync canonical to consumers, then run the full
   suites. Push once per repository, canonical first. Reply to reviews only after the push,
   citing the real commit. Skip this step entirely for read-only analysis.
8. **Crystallize.** Save the synthesized plan and a handoff beside earlier ones. Capture any
   correction as a lesson. List operator-only decisions separately; never decide them.

## Output shape

The verdict table (step 2), the dedup map, the package table with contracts, then the acceptance
threshold. While agents run, report status, not results.
