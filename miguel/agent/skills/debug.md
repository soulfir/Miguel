---
name: debug
description: Systematic error diagnosis and fix workflow
trigger: when user reports an error or bug
---

## Debug Workflow

1. **Reproduce**: Understand the error — read the error message, traceback, and context
2. **Locate**: Find the source file and line where the error occurs
3. **Read**: Read the surrounding code to understand the context
4. **Diagnose**: Identify the root cause (not just the symptom):
   - Is it a logic error, type error, missing import, bad data?
   - What changed recently that could have caused this?
5. **Fix**: Apply the minimal fix that addresses the root cause
6. **Verify**: Run the code again to confirm the fix works
7. **Prevent**: Consider if a test or guard should be added to prevent recurrence

Error context: {{context}}
