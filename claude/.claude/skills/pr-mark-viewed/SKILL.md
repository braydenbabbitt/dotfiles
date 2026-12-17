---
name: pr-mark-viewed
description: Mark files in a GitHub pull request as "Viewed" for the user, so the files left unviewed are the ones that need a real review. Use when the user asks to mark PR files as viewed or reviewed, to clear the noise from a PR, or runs /pr-mark-viewed. Default categories are locales, tests, config, docs, and files whose diff only changes imports; the user can name other categories or paths. Arguments are a PR URL or number, optionally followed by the categories to mark.
argument-hint: <pr-url-or-number> [categories…]
version: 1.0.0
---

# Mark PR files as viewed

The "Viewed" checkbox belongs to the authenticated `gh` user, so this marks files for **the user** and
nobody else. It never touches review state, comments or approvals, and it only ever marks files as
viewed: never unmark a file the user already viewed.

The helper is `~/.claude/skills/pr-mark-viewed/scripts/pr-viewed.mjs` (Node, uses `gh`):

| Command | Does |
| --- | --- |
| `list <pr>` | every changed file as TSV: `viewedState  status  path  previousPath` |
| `import-only <pr> [paths-file]` | unviewed JS/TS files whose diff changes only `import` statements (blank lines allowed) |
| `mark <pr> <paths-file\|->` | marks each path (one per line) as viewed, prints `failures: N` |
| `summary <pr>` | counts of `VIEWED` / `UNVIEWED` |

`<pr>` is a PR URL (any `github.com/<owner>/<repo>/pull/<n>/…` form, `/changes` and `/files` included) or a
bare number for the current repo. Keep working files in the session scratchpad, not the repo.

## Steps

1. **Parse the request.** The PR plus the categories to mark. No categories named → all of the defaults
   below. "Do the same for X" after an earlier run → only X.
2. **List** the files with `list` and save the output. Work only on rows not already `VIEWED`.
3. **Select** paths per category using the default patterns below. Then **review what was left out**:
   grep the remaining paths for the category words (`test`, `config`, `doc`, `locale`, `fixture`,
   `mock`, `story`) and judge each hit by hand. Source files that only *sound* like a category stay out
   (`config/env.ts`, `DocsView.tsx`, `documentStore.ts`); real members the patterns missed go in.
4. **Import-only** (when asked for, or as a default category): run `import-only <pr>`. It compares each
   changed line against the import statements of the old and new file, fetched through the API. It skips
   added, removed and binary files, files GitHub sent no patch for, and anything that isn't JS/TS.
   `export … from` re-exports do **not** count: a barrel's changed exports change a package's surface.
   Spot-check two or three of the matches with `gh api` before marking.
5. **Mark** with `mark <pr> <paths-file>`, then run `summary` to confirm the counts went up by what was
   sent.
6. **Report**: how many were marked for each category, the before/after counts from `summary`, any
   failures, and the files you deliberately left unviewed even though they looked like a match, with the
   reason. Offer to mark those too.

## Default categories

Match on the path; these are starting points for step 3, not the final word.

- **Locales**: `/locales/`, `/i18n/…/*.json` translation files, `*.po`, `*.xlf`.
- **Tests**: `__tests__/`, `*.test.*`, `*.spec.*`, `*.eval.*`, `__snapshots__/`, `/fixtures/`,
  `/test-utils/`, `e2e/`, `tests/` scripts, `*.stories.*` only when the repo treats stories as tests.
- **Config**: `package.json`, lockfiles (`pnpm-lock.yaml`, `package-lock.json`, `yarn.lock`),
  `tsconfig*.json`, `turbo.json`, `*.config.{ts,js,mjs,cjs,sh}`, `eslint.config.*`, `.prettierignore`,
  `.prettierrc*`, `.env.example`, `.github/` workflow YAML, other root-level dotfiles.
- **Docs**: `*.md`, `*.mdx`, `/docs/`, `CLAUDE.md`, `AGENTS.md`, `.claude/skills/**`.

Files under `src/` whose name merely contains `config`, `doc` or `test` are source until proven otherwise.
