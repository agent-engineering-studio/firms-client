# Contributing

Issues and pull requests are welcome.

- `uv sync --all-extras` once, so that the `claude` and `landcover` extras and
  their tests are in.
- Run `make check` before pushing: ruff, `mypy --strict` and pytest must be
  clean, the same gate CI runs.
- The README images are generated: `uv run python docs/make_images.py`
  redraws `docs/images/*.svg` from the live archives.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/).
- Contributions are accepted under the project's license, Apache-2.0
  (section 5 of the license: inbound = outbound). No separate CLA.
