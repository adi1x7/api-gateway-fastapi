# Contributing

Start with the [quick start](README.md#quick-start) to run the project, then use
the [development guide](docs/development.md) for the part you want to change.

## Working on a change

1. Create a branch and keep the change focused on one problem.
2. Follow the existing layout: gateway code in `gateway/`, UI code in `frontend/`,
   and downstream behavior in its service directory.
3. Add or update tests when changing authentication, data contracts, request
   forwarding or user interactions. Update the relevant guide when setup changes.
4. Run the relevant tests and build. For changes spanning services, also run the
   Compose smoke check and the browser acceptance steps in the development guide.
5. Describe the problem, the changed behavior and the checks you actually ran in
   your pull request. Mention checks that could not be run.

## Code style

Use four spaces for Python and Java, and two for frontend source. Ruff formats
Python and checks imports and common errors. Prettier formats the frontend;
ESLint checks TypeScript and React hook usage. CI runs the same checks.

From the repository root, with development dependencies installed:

```sh
python -m ruff check .
python -m ruff format --check .
```

From `frontend/`:

```sh
npm run lint
npm run format:check
npm test
npm run build
```

Use `python -m ruff format .` and `npm run format` to apply formatting. On Windows,
you can use `.\.venv\Scripts\python.exe` instead of `python` without activating
the environment.

Keep comments for decisions that are easy to get wrong: transaction boundaries,
retry behavior, cache isolation and concurrency. Prefer clear names over comments
that repeat the next line. Avoid unrelated cleanup in a behavior-changing patch.

## Keep local data local

Commit `.env.example` and dependency manifests/lockfiles. Do not commit `.env`,
generated credentials, API keys, database exports, dependency folders or build
output. The demo seed prints real credentials for your local stack; redact those
before sharing terminal output or screenshots.

Review `git status --short` and `git diff --check` before committing. Preserve
the MIT license notice and contributor history when publishing the repository.
