# Codex-usage

Keep this easy to read on a small Android phone. Explain findings in plain language.

- Use Python's standard library and manual commands only. Keep reports offline with CSS and inline SVG. Test all views in light and dark at 320px.
- Preserve local notes, history, archives and billing records. Use `./codex-watch refresh --offline --no-log` to preview the dashboard.
- Keep prompts, responses, tool arguments, raw IDs and credentials out of reports. Keep personal reports and account data out of Git. Only synthetic data belongs in fixtures and examples.
- Separate local usage from account limits. Count each request once. Keep unknown prices visible. Record the source for price changes.
- Run `python3 -B -m unittest -v` before committing or pushing. Run `./codex-watch demo` after report changes.
- Only publish or run quota-consuming benchmarks when explicitly asked.
