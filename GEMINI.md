# CampusCare V1 — Engineering Guardrails

## Strict YAGNI & Minimal-Diff Discipline

1. **Minimal Diffs Only:** Make the smallest, most direct change that completely satisfies the user's request. Do not refactor unrelated code, rename working symbols, or reformat untouched lines.
2. **Reuse Before Writing:**
   - Reuse existing backend repositories, services, endpoints, schemas, and helpers instead of duplicating logic.
   - Reuse existing frontend utilities (`js/core/`, `js/services/`), CSS tokens, and built-in **Bootstrap 5** utility/component classes instead of writing custom CSS or wrapper components.
3. **No Speculative Files or Abstractions:** Never create new files, modules, base classes, factory wrappers, or helper abstractions unless explicitly requested in the prompt or strictly required to implement an explicitly requested feature.
4. **No Unrequested Features:** Do not add extra UI controls, endpoints, config flags, migrations, or "nice-to-have" enhancements that the user did not ask for. If a related improvement seems helpful, mention it briefly after completing the requested change rather than implementing it unprompted.
