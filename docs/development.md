# Development Environment

**Status:** Accepted — see [ADR-003](decisions.md).

---

## 1. Current machine state (verified)

| Item | Value | Note |
|---|---|---|
| OS | Windows 11 (10.0.26200) | |
| Shell available to tooling | bash (MSYS / git-bash) | POSIX syntax, not PowerShell |
| Python installed | 3.14.9 (64-bit) | **left untouched** |
| pip | 26.1.2 | |
| Git | 2.53.0.windows.3 | identity configured globally |
| Working directory | `D:\project\AwalMula` | |

Nothing was installed, upgraded, or reconfigured to produce this state.

## 2. Target interpreter policy

**Target: Python 3.12.** The installed 3.14.9 is not modified and is not the build
target.

- `pyproject.toml` will declare `requires-python` once the upper bound is verified;
  the intent is `>=3.12`.
- Code must remain valid on 3.12: no 3.13+ syntax, no reliance on newer stdlib
  signatures.
- Creating a 3.12 virtual environment is a separate, later, explicit step. It is not
  part of this repository's scaffolding.

## 3. Dependency verification gate

**No implementation work starts until every dependency below is confirmed to have a
Python 3.12-compatible release with wheels for Windows x86-64.**

| Need | Candidate | Verification required |
|---|---|---|
| HTTP client | `httpx` | 3.12 support, timeout/retry ergonomics |
| Data models / validation | `pydantic` (v2) | compiled wheel availability |
| Config | `pydantic-settings` or stdlib | — |
| CLI | `typer` or `click` | — |
| EPUB read | `ebooklib` or `lxml` + `zipfile` | maintenance status matters more than features |
| EPUB write | `ebooklib` or hand-built OCF/OPF | must support EPUB 3 nav documents |
| HTML/XML parsing | `lxml` | wheels for Windows; C build fallback documented |
| Token counting | model-specific tokenizer, or API-side token accounting | avoid a heavy local tokenizer if counts can be derived |
| Retry | `tenacity` or hand-written | keep dependency count low |
| Testing | `pytest`, `pytest-cov` | — |
| Linting / formatting | `ruff` | single tool replaces flake8+isort+black |
| Typing | `mypy` (optional) or `pyright` | decide before first module |
| Migrations | stdlib `sqlite3` + own migration runner | avoid an ORM dependency |

Recording rule: when a candidate is confirmed, note the exact version tested in
`pyproject.toml`, not in prose here.

## 4. Local setup (to be executed later, not now)

```bash
# Do not run yet — documented for the implementation phase.
py -3.12 -m venv .venv
source .venv/Scripts/activate      # bash on Windows
python -m pip install -U pip
python -m pip install -e ".[dev]"
python scripts/init_db.py
pytest
```

## 5. Conventions

- `src/` layout: nothing imports from the working tree by accident.
- `pytest` markers: `@pytest.mark.network` for anything touching OpenRouter; excluded
  by default (`-m "not network"`).
- Formatting and linting by `ruff`, one config block in `pyproject.toml`.
- Database files, virtualenvs, secrets, and `data/` are gitignored — verify with
  `git status` before any commit.
- No secrets in the repository, ever. `.env.example` documents variable names only.
