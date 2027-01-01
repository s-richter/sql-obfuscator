# Milestones

Each milestone ends with its tests passing. A short validation note from a user who ran it
on real scripts follows as soon as real scripts are available; it does not hold up the next
milestone. Only pass or fail counts and the failing construct are reported back,
never a script.

| # | Milestone | Contents | Status |
|---|---|---|---|
| 0 | Foundation | Repo, CI, glossary and decision records, word lists, test scripts. | Done |
| 1 | Core CLI, T-SQL | `format`, `obfuscate`, `deobfuscate`, `map`; workspace with one script; keep-list; report; round-trip, leak and structure checks; SSMS scripts and sqlcmd variables; deobfuscating SQL and plain text. | Next |
| 2 | LLM loop | `bundle`, task mapping, ban-list, response handling and response reports; deobfuscating Markdown (including escaped underscores such as `frozen\_lion`), HTML and Mermaid. | Planned |
| 3 | Hive and numbers | Hive dialect and Hive variables, number obfuscation, several scripts sharing one workspace. | Planned |
| 4 | Procedure formatting | Format the queries inside procedure bodies. | Planned |
| 5 | Web UI | FastAPI backend and React + Vite frontend, running locally. | Planned |
| 6 | LLM connection | Direct, provider-agnostic API calls; user notes on tables and columns; diagrams. | Planned |
| 7 | Team use | Central server, multi-user, `sync` and auto-update from changed files. | Planned |
| - | Local analysis | "Which objects use this table?" and "do we have similar code elsewhere?" | Parked |

The LLM loop and Hive changed places on 1 January 2027: Hive is not needed at first, and the
loop shows whether the tool is useful. The ban-list moved with the loop because the task text
is checked against it. The page on milestone 0 in `docs/history/` shows the earlier order.

## Decided later, on purpose

- Which LLM providers to support: milestone 6.
- Web UI details: milestone 5.
- The number rule (decision record 0007) is proposed until milestone 3 has tested it on the
  literals scripts. Scientific-notation, hexadecimal and money values are settled then too.
- Multi-user and auto-update details: milestone 7. Originals come from files only, never
  from a live database; multi-user means a central server holding workspaces.
- Formatting the `Total = SUM(x)` alias form: not permitted until a script needs it
  (decision record 0009). Such statements stay as written.

## Checks every obfuscation must pass

1. **Round-trip:** deobfuscating the obfuscated script gives the formatted script exactly.
2. **Leak:** every word, string and comment in the obfuscated script is a replacement or was
   kept by a rule for that position (decision record 0010).
3. **Structure:** the obfuscated script has the same sequence of token types as the
   formatted script, counting every renamed word as a name token.
4. **Ban-list** (from milestone 2): nothing on the ban-list appears in the obfuscated script.

Tests additionally check that the same seed gives the same output.
