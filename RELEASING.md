# Releasing AgentTremor

The workflow `.github/workflows/release.yml` builds, checks and publishes. PyPI trusts
that workflow directly ("trusted publishing"), so there is no password or token to store.

A version number can be used **only once** on PyPI, even if you delete the release. So
rehearse on TestPyPI first.

## Once: set up the accounts

Do this before the first rehearsal.

1. **Accounts.** Register on [pypi.org](https://pypi.org/account/register/) and
   [test.pypi.org](https://test.pypi.org/account/register/). They are separate. Turn on
   two-factor login on both, and keep the recovery codes.
2. **Pending publishers.** On each site, open your account's "Publishing" page and add a
   pending publisher for GitHub:

   | Field | pypi.org | test.pypi.org |
   |---|---|---|
   | PyPI project name | `agenttremor` | `agenttremor` |
   | Owner | `soliergashev` | `soliergashev` |
   | Repository name | `agenttremor` | `agenttremor` |
   | Workflow name | `release.yml` | `release.yml` |
   | Environment name | `pypi` | `testpypi` |

   This does not reserve the name. Only the first upload does.
3. **Environments.** In the repository, open Settings > Environments. Create both before
   you run the workflow. GitHub creates a missing one by itself, without any protection.
   - `testpypi`: no rules needed.
   - `pypi`:
     - Turn on "Required reviewers" and add yourself.
     - Keep **"Prevent self-review" off**. You start the release and also approve it, so
       with this on, nobody could approve.
     - Under "Deployment branches and tags", choose "Selected branches and tags" and add
       one rule of the type **tag** with the pattern `v*`. Add no branch.
4. **Tag protection.** Open Settings > Rules > Rulesets and create a new **tag** ruleset:
   - Enforcement status: Active.
   - Target: include by pattern, `v*`.
   - Rules: "Restrict updates", "Restrict deletions" and "Block force pushes".

   Now nobody can quietly move a released tag to other code. Do not turn on "Restrict
   creations" unless you add yourself to the bypass list, or you cannot tag either.

## Every release

### 1. Prepare a pull request

Set the new version in these places. `tests/test_release.py` finds a forgotten one.

- `pyproject.toml` and `uv.lock`: `uv version <version>`
- `CHANGELOG.md`: a heading with the version
- `README.md`: the tag in the GitHub Action example
- `tests/test_release.py` and `tests/test_cli.py`: the expected version
- `examples/ci/baseline.json`: export it again:

  ```bash
  uv run agenttremor run examples/scenarios/hotel_booking.yaml \
      --agent examples.ci.agent:agent --trials 20 --output /tmp/new-baseline
  uv run agenttremor baseline /tmp/new-baseline/<run_id> --output examples/ci/baseline.json
  ```

### 2. Look at the two red checks, then merge

The checks `action` and `agent` **fail on purpose** in this pull request: the results of
the new version cannot be compared with the old baseline on `main`. But a red check can
also hide a real problem. Before you merge:

1. The three `checks` jobs must be green.
2. Open the logs of **both** red checks. In each one, confirm that the version mismatch is
   the only reason. The summary must contain exactly one failure, like this:

   ```text
   The baseline cannot be used: `the results come from different AgentTremor versions, 0.1.0.dev0 and 0.2.0`.
   ```

   It must not say that a threshold was violated, that a harness error happened, or that
   the agent got worse. If it says anything like that, do not merge.
3. Merge, and wait for CI on `main`. There, **every** job must be green, also `action`.
   It now compares with the new baseline.

### 3. Rehearse on TestPyPI

1. Open Actions > Release > Run workflow. Choose the branch `main` and enter a rehearsal
   version, for example `0.2.0rc1`.
2. All jobs must be green, except `pypi` and `check-pypi`, which are skipped. The job
   `check-testpypi` installs the package and runs `init`, `run` and `report`.
3. Look at `https://test.pypi.org/project/agenttremor/<version>/`. Is the text right, and
   do the links work? Links to the new tag work only after the release.

**To repeat a rehearsal, use the next number.** TestPyPI rejects a file that it already
has, also after you delete it there. So after `0.2.0rc1` use `0.2.0rc2`, then `0.2.0rc3`.
You do not need to change a file for that: the workflow sets this version only for its own
build. If something in the code was wrong, fix it on `main` first.

To try it yourself, use a new environment. Get the dependencies from PyPI first, and then
only AgentTremor from TestPyPI:

```bash
python3 -m venv /tmp/rehearsal && source /tmp/rehearsal/bin/activate
pip install "jinja2>=3.1" "pydantic>=2.10" "pyyaml>=6.0" "typer>=0.15"
pip install --no-deps --index-url https://test.pypi.org/simple/ agenttremor==0.2.0rc1
```

Never use both indexes in one command. Anyone can upload a package with the name of a
dependency to TestPyPI, and pip could choose that one.

### 4. Publish

1. Open Releases > Draft a new release. Create the tag `v<version>`, for example `v0.2.0`,
   with the target `main`. Copy the text from `CHANGELOG.md`. Publish the release.
2. The workflow checks that the tag matches the version and that the tagged commit is on
   `main`. Otherwise it stops. Then it runs the tests and builds the files.
3. The job `pypi` waits for you. Check that `build` is green, then choose Review
   deployments > `pypi` > Approve and deploy.
4. The last job, `check-pypi`, installs exactly this version from PyPI in a clean
   environment and runs `init`, `run` and `report`. It must be green.

## If something goes wrong

- **The build stops, and nothing was uploaded.** Delete the GitHub release. To delete the
  tag too, disable the tag ruleset for a moment, and turn it on again afterwards. Fix the
  problem on `main` and release again. The version number is still free.
- **The upload says that the file already exists.** That version is already published, or
  partly. Look at its page on PyPI. Never add `skip-existing`: it would hide that the
  published files are not the ones you just built.
- **`check-pypi` fails.** The version is already public. If it only could not be installed
  yet, run the failed job again. If the package is broken, "yank" the version on PyPI, so
  that new installs avoid it, and release a fix with a new number.
