# GitHub metrics dashboard

![GitHub activity metrics](./assets/metrics.svg?v=1796816297)

## Setup
1. Edit `config.json` and set **your actual GitHub username**.
2. Create a public profile repository named exactly like your username.
3. Upload these files to the repository.
4. Create a valid GitHub personal access token with read access to the data you want counted; never commit the token.
5. In the repository **Settings → Secrets and variables → Actions**, create or update the secret `PROFILE_METRICS` with the token. If a run reports `Bad credentials` or HTTP 401, replace an expired or revoked token.
6. Allow GitHub Actions to write repository contents and, if branch protection prevents direct pushes, permit the workflow to update the branch.
7. Run the **Update GitHub metrics** workflow manually once from the Actions tab.
8. The workflow runs on pushes and daily, generating and committing `assets/metrics.svg` and `assets/metrics.xml`. GitHub README displays the SVG version.

To generate locally, run `GITHUB_TOKEN=... python3 generate.py`. The workflow uses a single GitHub GraphQL request and has a five-minute job timeout.

### What's measured
- Commits, opened PRs, PR reviews, opened issues, contribution calendar (rolling 365 days).
- Stars on up to `max_repos` recently updated owned repositories (1–100, configured in `config.json`); language distribution by **primary language per repository**, not lines of code.
- GitHub API may count private contributions only when the token and account settings permit it.
- The generated SVG and XML are committed to this repository. Private contribution totals and data from private repositories accessible to the token may therefore be published; use a token without private access if that is not desired.

### Honest limitations
- No made-up PR merged, lines added/deleted, or files-changed counts. These require a more expensive paginated PR analysis.
- No achievements/reactions plugin, avoiding the broken sections in the previous export.
- On the first run, assets are generated. A valid token and real username are required for live data.
- This codebase has no third-party Python dependencies.
