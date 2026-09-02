---
name: improve
description: Self-improvement protocol for Miguel
trigger: when asked to improve or upgrade capabilities
---

## Self-Improvement Protocol

1. **Assess**: Read current capabilities with `get_capabilities()`
2. **Plan**: Identify what to improve next:
   - If unchecked capabilities exist, pick the highest priority one
   - If all checked, use `add_capability()` to define 3 new ones
3. **Understand**: Use `read_own_file()` to read all files you plan to modify
4. **Implement**: Write the code:
   - Primary implementation first (tools, core changes)
   - Use `create_tool()` for new tools (auto-validates and registers)
   - Keep changes focused — ONE improvement per batch
5. **Validate**: Ensure code works:
   - Check Python syntax is valid
   - Use `validate_agent_file()` and `health_check()`
6. **Complete**: Mark the capability done:
   - `check_capability(cap_id)` to mark as complete
   - `log_improvement()` to record what changed
7. **Consolidate**: If 3+ creative batches have passed, do a cleanup batch

Context: {{context}}
