# Setup

1. Edit `config.json` with your GitHub username, display name and title.
2. Create a public profile repository named exactly like your username and push these files.
3. Create a GitHub personal access token with read access to the data you want counted; never commit it.
4. In **Settings → Secrets and variables → Actions**, create or update the secret `PROFILE_METRICS` with the token. A `Bad credentials` or HTTP 401 error means the token is expired or revoked.
5. Allow GitHub Actions to write repository contents (and to push to the branch if it is protected).
6. Run the **Update GitHub metrics** workflow once from the Actions tab.

The workflow runs on pushes and daily. It regenerates `assets/metrics.svg`, `assets/metrics.xml` and `assets/projects.svg`, and commits them.

Generate locally with `GITHUB_TOKEN=... python3 generate.py`. Run the tests with `python3 -m unittest discover -s tests`.

## What is measured

- Opened PRs across the last two calendar years, including today, combine paginated account and search results. Commit totals combine deduplicated default-branch search results with your authored commits from those PRs, including commits that were squash-merged. They remain partial: GitHub search is limited to 1,000 results and up to 4,000 repositories, and commits outside your PRs or indexed default branches are excluded. Data is limited to repositories visible to the token.
- PR reviews, opened issues, activity mix, streaks and the contribution calendar use GitHub's contribution counts over a rolling 365 days. These count only contribution-eligible activity and require the token's `read:user` scope for private and internal contributions.
- Stars on up to `max_repos` (1–100, set in `config.json`) recently updated owned repositories.
- Languages weighted by code size across up to `max_repos` recently updated, non-fork repositories with your commits or pull requests. The `PROFILE_METRICS` token must have read access to private or internal repositories for them to count.
- Recent projects: the most recently pushed public, non-fork repositories.

## Limitations

- Merged PRs and lines added/deleted are not shown because they need expensive paginated analysis.
- Generated files are committed, so private contribution totals may become public if the token can see them.
