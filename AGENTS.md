# Codex-usage

Keep this easy to read on a small Android phone. Explain findings in plain language.

- Use Python's standard library and manual commands only. Keep reports offline with CSS and inline SVG. Test all views in light and dark at 320px.
- Preserve local notes, history, archives and billing records. Use `./codex-watch refresh --offline --no-log` to preview the dashboard.
- Keep prompts, responses, tool arguments, raw IDs, emails and credentials out of reports and Git. Public samples may contain aggregate usage/account snapshots, published only with `./codex-watch publish`; never include raw logs, account JSON, billing files, archives, or personal notes.
- Separate local usage from account limits. Count each request once. Keep unknown prices visible. Record the source for price changes.
- Run `python3 -B -m unittest -v` before committing or pushing. Run `./codex-watch demo` after report changes.
- Only publish or run quota-consuming benchmarks when explicitly asked. Publishing snapshots never runs a model prompt or refreshes account data.
