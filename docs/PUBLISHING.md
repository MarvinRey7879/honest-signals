# Publishing to PyPI

The package is **not on PyPI yet**. Until it is, the README documents installation from
this repository, which works today. This file is what you need to do to change that.

## Is the name available?

Yes, as of 2026-07-18. Checked, not assumed:

```
https://pypi.org/pypi/honest-signals/json   -> 404
https://pypi.org/simple/honest-signals/     -> 404
https://pypi.org/simple/honestsignals/      -> 404   (normalised form, also free)
https://test.pypi.org/pypi/honest-signals/json -> 404
```

PyPI normalises names (`-`, `_` and `.` all collapse, case is ignored), so
`honest-signals`, `honest_signals` and `honestsignals` are the same name to PyPI. All of
them are free. Nobody is squatting it.

Re-check before you upload — availability is first-come, and this was true on one day.
Registration happens on first successful upload; there is no separate reservation step.

## One-time setup

1. Create a PyPI account and turn on 2FA (mandatory for uploading).
2. Create an **API token** at <https://pypi.org/manage/account/token/>. For the very
   first upload the project does not exist yet, so the token has to be account-scoped
   ("Entire account"). After the first upload, replace it with a token scoped to just
   `honest-signals` and delete the account-wide one.
3. Put the token where twine will find it — either `~/.pypirc`:

   ```ini
   [pypi]
     username = __token__
     password = pypi-AgEIcHlwaS5vcmc...
   ```

   or as environment variables `TWINE_USERNAME=__token__` and `TWINE_PASSWORD=pypi-...`.

The token *is* the credential — it is not a password hint. Do not commit it.

## Publishing a release

From a clean checkout at the commit you want to ship:

```bash
# 0. bump `version` in pyproject.toml, commit, and tag
git tag v0.2.0 && git push --tags

# 1. build both artifacts into dist/
rm -rf dist
python -m build

# 2. validate the metadata PyPI will reject you for
python -m twine check dist/*

# 3. upload
python -m twine upload dist/*
```

`python -m build` and `python -m twine` need `pip install build twine` — do that in a
throwaway virtualenv, not in the project venv, so build tools never end up in the
dependency set.

Both steps have been run against this repo and pass:

```
Successfully built honest_signals-0.2.0.tar.gz and honest_signals-0.2.0-py3-none-any.whl
Checking dist\honest_signals-0.2.0-py3-none-any.whl: PASSED
Checking dist\honest_signals-0.2.0.tar.gz: PASSED
```

### Rehearse on TestPyPI first (optional, recommended for the first release)

TestPyPI is a separate site with separate accounts and its own token:

```bash
python -m twine upload --repository testpypi dist/*
pip install --index-url https://test.pypi.org/simple/ \
            --extra-index-url https://pypi.org/simple/ "honest-signals[cli]"
```

The `--extra-index-url` is not optional: `httpx` and `rich` are not on TestPyPI, so
without it the install fails for reasons that have nothing to do with this package.

## After the first successful upload

Update the README's install section: promote `pip install "honest-signals[cli]"` to the
first command and demote the `git+https://` form to a "from source" note. Right now that
ordering is deliberately the other way round, because the PyPI command does not work yet
and the repo is public.

## What is already done

`pyproject.toml` is complete for a release — you should not need to touch metadata:

- `name`, `version`, `description`, `readme` (`README.md`, rendered as the PyPI project
  page), `requires-python = ">=3.10"`
- `license = "MIT"` as a PEP 639 SPDX expression plus `license-files = ["LICENSE"]`, so
  the licence ships inside the wheel at `dist-info/licenses/LICENSE`. The old
  `License :: OSI Approved :: MIT License` classifier is deliberately **absent** — PyPI
  rejects a distribution that declares the licence both ways.
- classifiers: development status, audiences, OS, every supported Python minor, topics,
  `Typing :: Typed`
- `[project.urls]`: Homepage, Repository, Documentation, Issues, Changelog — these become
  the sidebar links on the project page
- `[project.scripts]` so `honest-signals` lands on PATH
- `[tool.hatch.build.targets.sdist]` keeps the sdist to source, tests and metadata

The build requires `hatchling>=1.27`; earlier versions do not understand PEP 639 and will
fail on the `license` field.

## Gotchas

- **A version number can never be reused.** If you upload `0.2.0` and then find a bug,
  you must ship `0.2.1`. Deleting a release does not free its version. This is why the
  TestPyPI rehearsal is worth the ten minutes.
- Check `python -m twine check` output rather than trusting the build to be enough. A
  wheel builds fine with metadata PyPI will refuse.
- `py.typed` is already in the package, so type information is shipped. Keep it in
  `src/honest_signals/` or the wheel silently loses typing for consumers.
