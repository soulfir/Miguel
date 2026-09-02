---
name: review
description: Code review with focus on correctness, security, and quality
trigger: when user asks for code review or feedback on code
---

## Code Review Workflow

1. **Read**: Read the entire file or diff to understand the full context
2. **Correctness**: Check for:
   - Logic errors, off-by-one errors, edge cases
   - Missing error handling at system boundaries
   - Race conditions (if concurrent code)
3. **Security**: Check for:
   - Injection vulnerabilities (SQL, command, XSS)
   - Hardcoded secrets or credentials
   - Unsafe file operations
   - Missing input validation at trust boundaries
4. **Quality**: Check for:
   - Clear naming and code organization
   - Unnecessary complexity or duplication
   - Missing or misleading comments
5. **Report**: Present findings organized by severity:
   - Critical (bugs, security) — must fix
   - Important (quality, maintainability) — should fix
   - Minor (style, nits) — consider fixing

Code to review: {{context}}
