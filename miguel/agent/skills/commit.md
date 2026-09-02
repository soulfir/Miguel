---
name: commit
description: Generate a git commit with a well-crafted message
trigger: when user asks to commit changes or save progress
---

## Git Commit Workflow

1. Run `git status` to see all changed files
2. Run `git diff --staged` to see staged changes (if any)
3. Run `git diff` to see unstaged changes
4. Analyze ALL changes and draft a commit message:
   - Summarize the nature of changes (feature, fix, refactor, docs, etc.)
   - Focus on WHY, not WHAT
   - Keep the first line under 72 characters
   - Add details in the body if needed
5. Stage relevant files: `git add <specific files>` (avoid `git add .`)
6. Create the commit with the drafted message
7. Report the commit hash and summary

Context: {{context}}
