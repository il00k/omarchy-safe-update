# Branch protection

Recommended settings for `main`:

1. Require a pull request before merging.
2. Require the CI checks to pass: `test`, CodeQL, `zizmor`, `actionlint`, `semgrep/ci`, and dependency review.
3. Dismiss stale approvals when new commits are pushed.
4. Block force pushes and branch deletion.
5. Enable GitHub private vulnerability reporting under **Settings → Code security**.

This repository does not merge or tag from automation.
