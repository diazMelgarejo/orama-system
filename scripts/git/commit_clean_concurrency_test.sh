#!/usr/bin/env bash
# Concurrency and ref-state cases for commit-clean (split out of commit_clean_test.sh).
# Run it directly or through commit_clean_test.sh (the single top-level entry point, which runs
# this file and aggregates its exit status). Each case is a function run in its own subshell with
# its own directory and EXIT trap (run_case), so one aborting case cannot hide the others.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=commit_clean_test_lib.sh
source "$SCRIPT_DIR/commit_clean_test_lib.sh"

# --- case t_merge_starts_mid_run ---
case_t_merge_starts_mid_run() {
# (t) A merge starts on the real index mid-run: the frozen tree predates it, so refuse; the
# merge belongs to the other operation and must stay.
ct="$cr/merge-start"; conc_fixture "$ct"
printf 'note\n' >"$ct/note.md"; git -C "$ct" add note.md
printf 'git reset -q\ngit merge --no-commit --no-ff feature >/dev/null\n' >"$ct.act"
ct_tip="$(git -C "$ct" rev-parse HEAD)"; ct_feature="$(git -C "$ct" rev-parse feature)"
conc_run "$ct" "$ct.act" -m "merge starts mid-run"
if conc_refused "$ct" "$ct.act" && [[ "$(git -C "$ct" rev-parse HEAD)" == "$ct_tip" ]] \
  && [[ "$(git -C "$ct" rev-parse -q --verify MERGE_HEAD || true)" == "$ct_feature" ]] \
  && git -C "$ct" diff --cached --name-only | grep -q '^feature.md$' \
  && grep -q 'MERGE_HEAD' "$ct.err"; then
  pass "merge started mid-run: refused, tip and the other merge's MERGE_HEAD and index kept"
else
  fail "merge started mid-run (rc=${conc_rc}, out=[$(cat "$ct.out")]): $(tr '\n' ' ' <"$ct.err" | cut -c1-300)"
fi
}
run_case t_merge_starts_mid_run case_t_merge_starts_mid_run

# --- case u_merge_aborted_mid_run ---
case_u_merge_aborted_mid_run() {
# (u) The merge is aborted mid-run: the frozen tree carried the merge, the parents must not
# silently shrink to one.
cu="$cr/merge-abort"; conc_fixture "$cu"
if require_merge "$cu" main feature; then
  printf 'git merge --abort\n' >"$cu.act"
  cu_tip="$(git -C "$cu" rev-parse HEAD)"
  conc_run "$cu" "$cu.act" -m "merge aborted mid-run"
  if conc_refused "$cu" "$cu.act" && [[ "$(git -C "$cu" rev-parse HEAD)" == "$cu_tip" ]] \
    && [[ ! -e "$cu/.git/MERGE_HEAD" ]] && git -C "$cu" diff --cached --quiet \
    && grep -q 'MERGE_HEAD' "$cu.err"; then
    pass "merge aborted mid-run: refused, tip kept, no one-parent commit, no merge files resurrected"
  else
    fail "merge aborted mid-run (rc=${conc_rc}, out=[$(cat "$cu.out")]): $(tr '\n' ' ' <"$cu.err" | cut -c1-300)"
  fi
fi
}
run_case u_merge_aborted_mid_run case_u_merge_aborted_mid_run

# --- case v_detached_then_branch ---
case_v_detached_then_branch() {
# (v) Detached at a commit, then a branch at the same commit is checked out mid-run: the write
# must not follow the new symref; the branch keeps its tip and the caller's staging is untouched.
cv="$cr/detached-switch"; conc_fixture "$cv"
git -C "$cv" checkout -q --detach
git -C "$cv" branch side
printf 'note\n' >"$cv/note.md"; git -C "$cv" add note.md
printf 'git checkout -q side\n' >"$cv.act"
cv_tip="$(git -C "$cv" rev-parse HEAD)"
conc_run "$cv" "$cv.act" -m "detached then switched"
if conc_refused "$cv" "$cv.act" && [[ "$(git -C "$cv" rev-parse side)" == "$cv_tip" ]] \
  && [[ "$(git -C "$cv" symbolic-ref -q HEAD || true)" == "refs/heads/side" ]] \
  && [[ "$(git -C "$cv" diff --cached --name-only)" == "note.md" ]]; then
  pass "detached HEAD replaced by a branch mid-run: refused, branch tip kept, staging untouched"
else
  fail "detached then branch checkout (rc=${conc_rc}, out=[$(cat "$cv.out")], side=$(git -C "$cv" rev-parse side))"
fi
}
run_case v_detached_then_branch case_v_detached_then_branch

# --- case w_index_reset_mid_run ---
case_w_index_reset_mid_run() {
# (w) The real index is reset to empty mid-run: the frozen tree still holds what was staged
# when commit-clean started, so the commit is that tree (never an empty commit), and the reset
# index is left exactly as the other operation made it.
cw="$cr/index-reset"; conc_fixture "$cw"
printf 'note\n' >"$cw/note.md"; git -C "$cw" add note.md
printf 'git read-tree --empty\n' >"$cw.act"
cw_tip="$(git -C "$cw" rev-parse HEAD)"
conc_run "$cw" "$cw.act" -m "index reset mid-run"
if [[ "$conc_rc" -eq 0 && -e "$cw.act.done" && ! -e "$cw.act.failed" ]] \
  && [[ "$(cat "$cw.out")" == "$(git -C "$cw" rev-parse HEAD)" ]] \
  && [[ "$(git -C "$cw" rev-parse HEAD^)" == "$cw_tip" ]] \
  && git -C "$cw" cat-file -e "HEAD:note.md" 2>/dev/null \
  && [[ -z "$(git -C "$cw" ls-files)" ]]; then
  pass "index reset mid-run: commit holds the frozen tree (not empty), reset index untouched"
else
  fail "index reset mid-run (rc=${conc_rc}): $(tr '\n' ' ' <"$cw.err" | cut -c1-300)"
fi
}
run_case w_index_reset_mid_run case_w_index_reset_mid_run

# --- case x_branch_advances_mid_run ---
case_x_branch_advances_mid_run() {
# (x) The branch advances mid-run (through the same stub-action route as the cases above).
cx="$cr/advance"; conc_fixture "$cx"
printf 'note\n' >"$cx/note.md"; git -C "$cx" add note.md
cat >"$cx.act" <<'ACT'
tip="$(git rev-parse HEAD)"
other="$(git commit-tree "${tip}^{tree}" -p "$tip" -m concurrent)"
git update-ref refs/heads/main "$other" "$tip"
ACT
conc_run "$cx" "$cx.act" -m "loses the race"
if conc_refused "$cx" "$cx.act" && [[ "$(git -C "$cx" log -1 --format=%s)" == "concurrent" ]] \
  && [[ "$(git -C "$cx" diff --cached --name-only)" == "note.md" ]] && grep -q 'moved' "$cx.err"; then
  pass "branch advanced mid-run: refused, concurrent tip kept, staging untouched"
else
  fail "branch advanced mid-run (rc=${conc_rc}): $(tr '\n' ' ' <"$cx.err" | cut -c1-300)"
fi
}
run_case x_branch_advances_mid_run case_x_branch_advances_mid_run

# --- case y_shallow_amend ---
case_y_shallow_amend() {
# (y) Shallow clone: the tip's parent header names an object this clone does not have.
cy_src="$cr/shallow-src"; make_fixture "$cy_src"
printf 'two\n' >"$cy_src/two.txt"; git -C "$cy_src" add two.txt; git -C "$cy_src" commit -q -m two
cy="$cr/shallow"
git clone -q --depth 1 "file://$cy_src" "$cy" 2>/dev/null
git -C "$cy" config user.name "Test User"; git -C "$cy" config user.email "codex@openai.com"
mkdir -p "$cy/scripts/git"
for helper in commit-clean.sh verify-staged-for-commit.sh banned_attribution_lib.sh private_literal_gate.py; do
  install -m 0755 "$SCRIPT_DIR/$helper" "$cy/scripts/git/$helper"
done
printf 'amended\n' >"$cy/two.txt"; git -C "$cy" add two.txt
cy_tip="$(git -C "$cy" rev-parse HEAD)"
cy_out="$(run_in_repo "$cy" bash "$cc" --amend -m "shallow amend" 2>"$cr/shallow.err")" && cy_rc=0 || cy_rc=$?
if [[ "$cy_rc" -ne 0 && -z "$cy_out" && "$(git -C "$cy" rev-parse HEAD)" == "$cy_tip" ]] \
  && grep -q 'not available' "$cr/shallow.err"; then
  pass "--amend at a shallow tip refuses (parent object unavailable); tip unchanged"
else
  fail "shallow --amend (rc=${cy_rc}, out=[${cy_out}]): $(tr '\n' ' ' <"$cr/shallow.err" | cut -c1-300)"
fi
}
run_case y_shallow_amend case_y_shallow_amend

# --- case z_amend_merge_commit ---
case_z_amend_merge_commit() {
# (z) Amending a merge commit keeps every parent.
cz="$cr/amend-merge"; conc_fixture "$cz"
if require_merge "$cz" main feature; then
  run_in_repo "$cz" bash "$cc" -m "the merge" >/dev/null 2>&1 || fail "could not create the merge commit to amend"
  cz_parents="$(git -C "$cz" rev-list --parents -n1 HEAD | cut -d' ' -f2-)"
  printf 'more\n' >"$cz/more.txt"; git -C "$cz" add more.txt
  run_in_repo "$cz" bash "$cc" --amend -m "the merge, amended" >/dev/null 2>"$cr/amend-merge.err" && cz_rc=0 || cz_rc=$?
  if [[ "$cz_rc" -eq 0 && "$(git -C "$cz" rev-list --parents -n1 HEAD | cut -d' ' -f2-)" == "$cz_parents" \
    && "$(git -C "$cz" log -1 --format=%s)" == "the merge, amended" ]] \
    && [[ "$(printf '%s\n' "$cz_parents" | wc -w | tr -d ' ')" -eq 2 ]]; then
    pass "--amend of a merge commit keeps both parents"
  else
    fail "--amend of a merge commit (rc=${cz_rc}): $(tr '\n' ' ' <"$cr/amend-merge.err" | cut -c1-300)"
  fi
fi
}
run_case z_amend_merge_commit case_z_amend_merge_commit

# --- case aa_ref_lock_failure ---
case_aa_ref_lock_failure() {
# (aa) update-ref fails on a held ref lock although the tip did not move: Git's message stays
# and the text does not claim a moved tip.
ca2="$cr/lock"; make_fixture "$ca2"
git -C "$ca2" branch -M main
printf 'note\n' >"$ca2/note.md"; git -C "$ca2" add note.md
ca2_tip="$(git -C "$ca2" rev-parse HEAD)"
: >"$(git -C "$ca2" rev-parse --absolute-git-dir)/refs/heads/main.lock"
ca2_out="$(run_in_repo "$ca2" env PATH="$cc_bin:$PATH" bash "$cc" -m "locked" 2>"$cr/lock.err")" && ca2_rc=0 || ca2_rc=$?
if [[ "$ca2_rc" -ne 0 && -z "$ca2_out" && "$(git -C "$ca2" rev-parse HEAD)" == "$ca2_tip" ]] \
  && grep -q 'Unable to create' "$cr/lock.err" && grep -q 'did not move' "$cr/lock.err" \
  && ! grep -q 'tip moved\|moved during' "$cr/lock.err"; then
  pass "ref lock failure: Git's message kept, no false 'tip moved' claim"
else
  fail "ref lock failure (rc=${ca2_rc}): $(tr '\n' ' ' <"$cr/lock.err" | cut -c1-300)"
fi
}
run_case aa_ref_lock_failure case_aa_ref_lock_failure

lib_finish commit_clean_concurrency_test
