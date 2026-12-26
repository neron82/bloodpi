# Team Coding Style (local examples)

These instructions are shared context for local runs started from this example config.

## General
- Prefer small, focused changes; keep diffs minimal.
- Match the surrounding code style rather than introducing new conventions.
- Run the project's real test commands before reporting work as done; never invent output.

## Naming and files
- Use existing file and symbol naming conventions in the repository.
- Add new files only when necessary; edit existing files in place.

## Safety
- Never copy secrets, API keys, or credentials into files or logs.
- Keep local endpoints and paths specific to this machine out of committed code.
