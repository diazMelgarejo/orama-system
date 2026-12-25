# stacked-pr-naming checklist

Eval for the OSSF Part 2 `composable-atom` skill. Existing core skills stay
Part 1 and are not scored against this list.

- [ ] Integration base matches the repo table on the reference card.
- [ ] Branch is `stack/NN-short-topic` (zero-padded `NN`).
- [ ] PR title is `[NN/TT → <integration-base>] <type>: <summary>`.
- [ ] `NN=00` GitHub base is the integration branch; `NN>00` GitHub base is `stack/(NN-1)-…` (where CI filters on the integration base, every base stays on it and the stack is by ancestry).
- [ ] Body first lines include Stack / GitHub base / Depends on.
- [ ] No parallel PRs targeting the same unique patch against the integration base.
