# YunJian Memory

The parent AstrBot repository rules also apply. Keep comments, logs and conventional commit subjects in English. Runtime modules import the host logger directly when logging is needed. Use Python 3.12+, pnpm for the dashboard, and keep data under StarTools.get_data_dir.

- Run Ruff, pytest, type checking, the frontend build and browser tests. Run the host integration suite against disposable data. Keep diagnostics free of private text or identifiers.
- Treat every recall path as an authorization boundary. Filter candidates in SQL, recheck live rows and never let generated text select a principal. Verify invalidation, deletion, restores and stale writes with tests.
- Keep _conf_schema.json authoritative. Match docs/API.md and the UI to backend changes, rebuild views/dashboard and update docs/zh and docs/en with navigation changes.
- Keep source, derived data, personal backups and CI fixtures separate. Package only the release allowlist. Do not publish releases, submit to a marketplace or push without explicit approval.
