# Releasing

1. Make sure the last `unstable` commit is green (tests, Ruff, mypy, build). The release does not run the tests again.
2. Set `__version__` in `src/core/constants.py` and `version` in `pyproject.toml` and `uv.lock` (for example `0.3.0`), update
   the "Where the project stands" paragraph in `ROADMAP.md` (`tests/test_docs_drift.py` fails if it does not name the
   version), and move the `Changelog.md` entries from
   **Unreleased** into a `## 0.3.0 — YYYY-MM-DD` section. Merge that through a pull request.
3. Tag the merge commit and push the tag:
   ```bash
   git checkout main && git pull
   git tag v0.3.0
   git push origin v0.3.0
   ```
4. The **Release** workflow then:
   - fails at once if the tag and `__version__` differ,
   - builds the Windows app (zip and portable zip), plus the experimental Linux tarball
     and macOS `.app` zip (if one of those fails the release still goes out without it),
   - writes `SHA256SUMS` and the release notes (from the version's Changelog section, or **Unreleased** if there is none),
   - writes a software bill of materials (`InstaDown-v<version>-sbom.cdx.json`, CycloneDX 1.5, from `uv.lock`, runtime packages only) and lists it in `SHA256SUMS`,
   - signs `SHA256SUMS` with cosign 3 (the app verifies this signature before installing an update; after the first
     release signed this way, check for an update from the previous version and confirm the prompt mentions a valid signature),
   - records build provenance for the zips (verify with `gh attestation verify <file> --repo isomerph/InstaDown`),
   - publishes the GitHub release. Versions below 1.0, and tags with a suffix such as `-rc1`, are marked pre-release.
5. Open the release page, read the notes, and (once you have a certificate) check the files are signed.

You can also publish the release on the GitHub website (which creates the tag). It then appears at once with only the
source archives; when the build finishes, the workflow adds the Windows, Linux and macOS files, the checksums and the
signature to that same release, and keeps your title, notes and pre-release choice. Pushing the tag yourself is still
cleaner, because nothing shows up until the files are ready.

Release files and signatures carry the repository name. Releases made before the rename to InstaDown (up to 0.2.0) are
signed as `isomerph/Media-Downloader`, later ones as `isomerph/InstaDown`; an installed 0.2.0 looks for the old name, so it
cannot update itself to the first InstaDown release and that one is installed by hand (say so in its release notes).

If a release fails halfway, delete the tag (`git push --delete origin v0.3.0` and `git tag -d v0.3.0`), fix the cause,
and tag again. Never reuse a version number for different files once people may have downloaded it.

Signing is optional: store the certificate as the secrets `CODE_SIGN_PFX_BASE64` and `CODE_SIGN_PASSWORD` and the build
signs every `.exe` automatically.
