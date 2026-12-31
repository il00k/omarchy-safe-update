# Contributing

## Run the checks

This project uses Python 3.11 or newer and the standard library only. There is nothing to `pip install`.

```bash
python3 -m unittest discover -s tests -v
shellcheck -x install.sh uninstall.sh bin/omarchy-safe-update helpers/omarchy-safe-update-download
```

## Dependency updates

GitHub Dependabot opens the dependency pull requests from [`.github/dependabot.yml`](.github/dependabot.yml). It waits 7 days after a release before proposing that version. Non-major GitHub Actions updates are grouped. `github/codeql-action` updates have their own group so every step stays on one SHA.

Keep every GitHub Actions `uses:` value on a full commit SHA, and keep the version comment beside that SHA.

## Documentation

User and contributor guides are in [`docs/`](docs/README.md). Keep those pages in plain language when you change behavior.

## Security

Do not open a public issue for a vulnerability. Use GitHub private vulnerability reporting, as described in [SECURITY.md](SECURITY.md).
