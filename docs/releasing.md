# Releasing

Releases are built by GitHub Actions (`.github/workflows/release.yml`) when a
version tag is pushed.

1. Update `__version__` in `css2table/__init__.py` and add a section to
   `CHANGELOG.md`. Merge this into `main`.
2. Tag the merge commit and push the tag:

   ```sh
   git tag v0.1.0
   git push origin v0.1.0
   ```

3. The workflow checks that the tag matches `__version__`, runs the tests,
   builds the sdist and wheel and creates a GitHub Release with both files
   attached and generated release notes. Tags containing `a`, `b`, `rc` or
   `dev` (e.g. `v0.2.0rc1`) become pre-releases.

## Publishing to PyPI (one-time setup)

The PyPI job is skipped until it is enabled. It uses
[trusted publishing](https://docs.pypi.org/trusted-publishers/), so no API
token is stored in GitHub.

1. On PyPI, go to *Your account → Publishing → Add a new pending publisher*
   and enter:
   - PyPI project name: `css2table`
   - Owner: `mgroeber9110`
   - Repository name: `css2table`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
2. In the GitHub repository, create the environment `pypi` under
   *Settings → Environments* (optionally with required reviewers, so each
   upload needs a click).
3. Under *Settings → Secrets and variables → Actions → Variables*, add the
   repository variable `PUBLISH_TO_PYPI` with the value `true`.

From then on every release tag also uploads the package to PyPI. A tag that
was already released cannot be uploaded again; bump the version instead.
