---
name: ecc-sync
description: Mandatory post-merge workflow — run after any ECC Tools PR is merged into this repo.
---

# /ecc-sync — ECC Post-Merge Sync

Run this immediately after merging any ECC Tools PR.

## Steps

```bash
git pull origin main
```

Then in Claude Code:

```text
/instinct-import .claude/homunculus/instincts/inherited/orama-system-instincts.yaml
/instinct-status
```

Then commit:

```bash
git switch -c <yyyy-mm-dd-NNN-ecc-sync>
git add .claude/homunculus/instincts
TZ=UTC0 git commit -m "chore(ecc): post-merge instinct import sync"
git push -u origin HEAD && gh pr create --draft --fill   # push once; the operator merges
```

## Related

- Lessons file: `.claude/lessons/LESSONS.md`
- Instincts YAML: `.claude/homunculus/instincts/inherited/orama-system-instincts.yaml`
- Mother skill: `bin/orama-system/SKILL.md` (load this before and after any major merge)
- Companion repo sync: run the same command in Perplexity-Tools after merging PT ECC PRs
