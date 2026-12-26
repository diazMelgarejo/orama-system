# Pre-scrub residual reconciliation (2026-10-23)

> **Status:** record only - no code is replayed. **Base:** `origin/main` at the time of writing.
> **Why this exists:** a local orama checkout still carried 13 commits that no tree-twin or
> patch-id in rewritten `origin/main` matches. This note records why none of them should be
> re-applied, so the question is not re-derived.

## Method (read-only, in order)

1. Tree-twin scan (`scripts/git/reanchor_scan.sh`): no orphaned refs; local tips have no exact twin.
2. `git cherry origin/main <tip>`: 13 patch-unique commits (about 1,100 others already in main).
3. Per-commit 3-way analysis: base = the commit's parent, theirs = `origin/main`, using
   `git merge-tree --write-tree --merge-base=<parent>`. Every commit conflicts in isolation, which is
   expected for pre-scrub trees against rewritten history.
4. Line containment: share of each commit's non-trivial added lines already present in main's
   current copy of the same file (or its relocated path).
5. Residual classification: moved, deleted in main, never-in-main, or evolved in place.

Graph counts (ahead/behind, merge-base) were not used; they are invalid across the rewrite.

## Result per commit

| Commit | Subject (short) | Containment in main | Verdict |
| --- | --- | --- | --- |
| `347e6e38`, `54d26e67` | session-state plan (2026-04-26) | 96% | absorbed; carried path/IP/email/token-like literals |
| `806ea637`, `3841839b` | repo-hygiene CI fixes | 94% | absorbed (1 trivial line differs) |
| `56f24a60` | Ollama-first architecture | 49% | superseded; HITL doc is now a stub, CLAUDE.md states the hard requirements |
| `52822d55`, `9ae3151a` | doc removals | n/a | main contradicts the deletion (keeps stub / neutral rewrite) |
| `8fa1d184` | co-author policy, audits | 21% | superseded by the wrapper scripts and the wiki 08 policy section |
| `87d28e8d`, `3b209f84` | merge-artifact squashes | 69-74% | PRs already landed; sources relocated under `src/` |
| `4bac073d` | harmonize PR | 64% | landed; fork patch deleted in main; `LESSONS.md` is generated |
| `97716dc2` | v2 docs 25 and 26 | 99% | absorbed |
| `054722e1` | externalize private literals | 86% | mostly absorbed; residual attribution lines superseded |

## Residual files (36, de-duplicated)

- 0 files are absent from main's history; nothing never landed.
- 2 were deleted deliberately by a later main commit (fork-patch files).
- 12 were relocated (mostly into `src/`); relocated copies contain 84-100% of the added lines.
- 22 still exist in main in evolved form (several are now redirect stubs or thin wrappers).

## Do not replay

- **Security regression:** the pre-scrub portal change embedded a bearer token in served HTML for
  loopback requests. Main removed this on purpose (commit `812adac8`, auth hardening); the current
  helper states it never embeds bearer tokens in HTML.
- **Re-contamination:** added lines in several of the 13 match workstation-path, LAN-IP, email and
  token-like patterns (counts only; values intentionally not recorded here). When one side holds a
  literal and the other a redacted form, keep the redacted side.
- **Generated files:** do not hand-merge `docs/LESSONS.md`; regenerate through the memory pipeline.

## Recommendation

- Open no code PR for these 13 commits. Treat them as superseded history.
- Keep local-only backup tags on the old tips until the owner confirms the scrub decision.
- To realign a stale local checkout, move the local ref to `origin/main` after tagging the old tip
  (see `bin/orama-system/skills/git-history-surgery/references/reanchor-after-rewrite.md`).

## Limits of this record

- Containment is textual, not behavioural; no test suite was run against the old commits.
- Containment compares stripped lines; a reordered or reformatted line counts as absent.
- Applies to the commits listed; other stale branches were scanned by tree twin only.
