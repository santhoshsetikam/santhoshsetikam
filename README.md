# GitHub metrics dashboard

![GitHub activity metrics](./assets/metrics.svg)

## Setup
1. Edit `config.json` and set **your actual GitHub username**.
2. Create a public profile repository named exactly like your username.
3. Upload these files to the repository.
4. Create a fine-grained personal access token with **read-only** access to the repositories you want counted. If you need private contribution visibility, grant appropriate read permissions; never commit the token.
5. In the repository **Settings → Secrets and variables → Actions**, create secret `PROFILE_METRICS`.
6. In **Settings → Actions → General**, enable workflow **Read and write permissions** if necessary.
7. Run the **Update GitHub metrics** workflow manually once from the Actions tab.
8. The workflow refreshes the XML/SVG daily. GitHub README displays the SVG version.

### What's measured
- Commits, opened PRs, PR reviews, opened issues, contribution calendar (rolling 365 days).
- Stars on up to 100 recently updated owned repositories; language distribution by **primary language per repository**, not lines of code.
- GitHub API may count private contributions only when the token and account settings permit it.

### Honest limitations
- No made-up PR merged, lines added/deleted, or files-changed counts. These require a more expensive paginated PR analysis.
- No achievements/reactions plugin, avoiding the broken sections in the previous export.
- On the first run, assets are generated. A valid token and real username are required for live data.
- This codebase has no third-party Python dependencies.
