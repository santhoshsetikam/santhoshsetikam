#!/usr/bin/env python3
"""Generate an animated SVG GitHub metrics dashboard from real GitHub API data.

No third-party dependencies. Requires GITHUB_TOKEN.
"""
import collections
import datetime
import html
import json
import math
import os
import re
import sys
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
QUERY = """query($login:String!,$from:DateTime!,$to:DateTime!,$maxRepos:Int!){user(login:$login){id
contributionsCollection(from:$from,to:$to){totalCommitContributions totalPullRequestContributions
totalIssueContributions totalPullRequestReviewContributions
contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}
repositories(first:$maxRepos,ownerAffiliations:OWNER,orderBy:{field:UPDATED_AT,direction:DESC}){
nodes{name description isFork isPrivate pushedAt stargazerCount primaryLanguage{name color}}}
repositoriesContributedTo(first:$maxRepos,includeUserRepositories:true,contributionTypes:[COMMIT,PULL_REQUEST],orderBy:{field:UPDATED_AT,direction:DESC}){
nodes{isFork languages(first:100,orderBy:{field:SIZE,direction:DESC}){edges{size node{name color}}}}}}}"""

PR_QUERY = """query($login:String!,$cursor:String){user(login:$login){
pullRequests(first:20,after:$cursor,orderBy:{field:CREATED_AT,direction:DESC}){
pageInfo{hasNextPage endCursor}
nodes{id url createdAt commits(first:100){pageInfo{hasNextPage endCursor}
nodes{commit{oid authoredDate author{user{id}}}}}}}}}"""

PR_BY_NUMBER_QUERY = """query($owner:String!,$name:String!,$number:Int!){
repository(owner:$owner,name:$name){pullRequest(number:$number){id url createdAt
commits(first:100){pageInfo{hasNextPage endCursor}
nodes{commit{oid authoredDate author{user{id}}}}}}}}"""

PR_COMMITS_QUERY = """query($id:ID!,$cursor:String){node(id:$id){... on PullRequest{
commits(first:100,after:$cursor){pageInfo{hasNextPage endCursor}
nodes{commit{oid authoredDate author{user{id}}}}}}}}"""

HEAT = ["#1b2a41", "#0e5a63", "#0d9488", "#2dd4bf", "#99f6e4"]
FALLBACK_COLORS = ["#5eead4", "#60a5fa", "#a78bfa", "#f59e0b", "#fb7185", "#34d399"]
ACTIVITY = [("Commits", "#2dd4bf"), ("Pull requests", "#60a5fa"), ("Reviews", "#a78bfa"), ("Issues", "#f59e0b")]


def esc(value):
    return html.escape(str(value), quote=True)


def graphql(variables, token, query=QUERY):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
            "User-Agent": "profile-metrics-dashboard",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code == 401:
            sys.exit("GitHub rejected the token (HTTP 401). Create a new personal access token and update the PROFILE_METRICS secret.")
        raise
    if data.get("errors"):
        raise RuntimeError(str(data["errors"]))
    return data["data"]


def search_items(kind, query, item_key, token):
    items = set()
    incomplete = False
    for page in range(1, 11):
        params = urllib.parse.urlencode({"q": query, "per_page": 100, "page": page})
        req = urllib.request.Request(
            f"https://api.github.com/search/{kind}?{params}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + token,
                "User-Agent": "profile-metrics-dashboard",
            },
        )
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.load(resp)
        if (type(data.get("total_count")) is not int or data["total_count"] < 0
                or type(data.get("incomplete_results")) is not bool or not isinstance(data.get("items"), list)):
            raise RuntimeError(f"Invalid GitHub {kind} search response")
        incomplete = incomplete or data["incomplete_results"]
        items.update(item[item_key] for item in data["items"])
        if page * 100 >= data["total_count"]:
            break
        if not data["items"]:
            raise RuntimeError(f"GitHub {kind} search returned an empty page before the end")
    else:
        incomplete = True
    if incomplete:
        print(f"Warning: GitHub {kind} search returned incomplete results.", file=sys.stderr)
    return items, incomplete


def next_cursor(connection):
    info = connection["pageInfo"]
    if not info["hasNextPage"]:
        return None
    if not info["endCursor"]:
        raise RuntimeError("GitHub returned a missing pagination cursor")
    return info["endCursor"]


def pull_request_activity(user, user_id, start, end, searched_urls, token):
    commits = set()
    seen = set()

    def collect(pr):
        created = datetime.datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00")).date()
        if not start <= created <= end or pr["url"] in seen:
            return
        seen.add(pr["url"])
        connection = pr["commits"]
        while True:
            for entry in connection["nodes"]:
                commit = entry["commit"]
                author = commit["author"]
                authored = datetime.datetime.fromisoformat(commit["authoredDate"].replace("Z", "+00:00")).date()
                if author and author["user"] and author["user"]["id"] == user_id and start <= authored <= end:
                    commits.add(commit["oid"])
            commit_cursor = next_cursor(connection)
            if commit_cursor is None:
                break
            data = graphql({"id": pr["id"], "cursor": commit_cursor}, token, PR_COMMITS_QUERY)
            if not data.get("node"):
                raise RuntimeError("GitHub pull request not found while fetching commits")
            connection = data["node"]["commits"]

    cursor = None
    while True:
        data = graphql({"login": user, "cursor": cursor}, token, PR_QUERY)
        if not data.get("user"):
            raise RuntimeError("GitHub user not found while fetching pull requests")
        pull_requests = data["user"]["pullRequests"]
        reached_start = False
        for pr in pull_requests["nodes"]:
            created = datetime.datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00")).date()
            if created < start:
                reached_start = True
                break
            collect(pr)
        cursor = next_cursor(pull_requests)
        if reached_start or cursor is None:
            break
    for url in sorted(searched_urls - seen):
        parsed = urllib.parse.urlsplit(url)
        parts = parsed.path.strip("/").split("/")
        if parsed.scheme != "https" or parsed.netloc != "github.com" or len(parts) != 4 or parts[2] != "pull" or not parts[3].isdigit():
            raise RuntimeError("GitHub search returned an invalid pull request URL")
        data = graphql({"owner": parts[0], "name": parts[1], "number": int(parts[3])}, token, PR_BY_NUMBER_QUERY)
        if not data.get("repository") or not data["repository"].get("pullRequest"):
            raise RuntimeError("GitHub pull request from search is not accessible")
        collect(data["repository"]["pullRequest"])
    return len(seen), commits


def two_year_start(today):
    try:
        return today.replace(year=today.year - 2)
    except ValueError:
        return today.replace(year=today.year - 2, day=28)


def heat_level(n):
    return 0 if n == 0 else 1 if n < 3 else 2 if n < 6 else 3 if n < 10 else 4


def streaks(days):
    """Return (current, longest) consecutive-day streaks; today with no activity yet doesn't break the current one."""
    longest = run = 0
    for day in days:
        run = run + 1 if day["contributionCount"] else 0
        longest = max(longest, run)
    current = 0
    for day in reversed(days):
        if day["contributionCount"]:
            current += 1
        elif day is not days[-1]:
            break
    return current, longest


def card(x, y, w, h, delay):
    return f'<rect class="panel rise" style="animation-delay:{delay}ms" x="{x}" y="{y}" width="{w}" height="{h}" rx="18"/>'


def stat_cards(metrics):
    out = []
    for i, (label, value, color) in enumerate(metrics):
        x, y = 48 + (i % 3) * 309, 200 + (i // 3) * 110
        delay = 150 + i * 90
        out.append(
            f'<g class="rise" style="animation-delay:{delay}ms">'
            f'<rect class="panel" x="{x}" y="{y}" width="287" height="96" rx="18"/>'
            f'<rect x="{x + 20}" y="{y}" width="48" height="3" rx="1.5" fill="{color}" filter="url(#glow)"/>'
            f'<text x="{x + 20}" y="{y + 36}" class="label">{esc(label)}</text>'
            f'<text x="{x + 20}" y="{y + 77}" class="value" fill="{color}">{value:,}</text></g>'
        )
    return out


def donut(values, total):
    radius, circ = 58, 2 * math.pi * 58
    cx, cy = 130, 548
    out = [card(48, 432, 440, 210, 700), '<text x="72" y="466" class="title">Activity mix (1y)</text>',
           f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="#1b2a41" stroke-width="16"/>']
    offset = 0.0
    for (label, color), value in zip(ACTIVITY, values):
        length = circ * value / total if total else 0
        if length:
            out.append(
                f'<circle class="arc" style="--c:{circ:.1f};animation-delay:{900 + int(offset)}ms" cx="{cx}" cy="{cy}" r="{radius}" fill="none" '
                f'stroke="{color}" stroke-width="16" stroke-dasharray="{max(length - 2, 0.1):.1f} {circ:.1f}" '
                f'stroke-dashoffset="{-offset:.1f}" transform="rotate(-90 {cx} {cy})"/>'
            )
        offset += length
    out.append(f'<text x="{cx}" y="{cy + 8}" text-anchor="middle" class="big">{total:,}</text>')
    for i, ((label, color), value) in enumerate(zip(ACTIVITY, values)):
        y = 500 + i * 34
        pct = f"{100 * value / total:.0f}%" if total else "0%"
        out.append(
            f'<circle cx="250" cy="{y - 5}" r="6" fill="{color}"/><text x="268" y="{y}" class="legend">{esc(label)}</text>'
            f'<text x="460" y="{y}" text-anchor="end" class="legend strong">{pct}</text>'
        )
    return out


def streak_panel(current, longest, active, best):
    out = [card(512, 432, 440, 210, 800), '<text x="536" y="466" class="title">Consistency (1y)</text>']
    items = [("Current streak", f"{current}d", "#fb7185"), ("Longest streak", f"{longest}d", "#f59e0b"),
             ("Active days", f"{active}", "#2dd4bf"), ("Best day", f"{best}", "#a78bfa")]
    for i, (label, value, color) in enumerate(items):
        x, y = 536 + (i % 2) * 200, 505 + (i // 2) * 68
        out.append(f'<text x="{x}" y="{y}" class="label">{label}</text><text x="{x}" y="{y + 34}" class="mid" fill="{color}">{value}</text>')
    return out


def calendar(weeks):
    out = [card(48, 666, 904, 178, 900), '<text x="72" y="700" class="title">Contribution calendar (1y)</text>']
    month_seen = None
    for wi, week in enumerate(weeks[-53:]):
        days = week["contributionDays"]
        if days:
            month = days[0]["date"][5:7]
            if month != month_seen:
                month_seen = month
                name = datetime.date.fromisoformat(days[0]["date"]).strftime("%b")
                out.append(f'<text x="{72 + wi * 16}" y="722" class="tiny">{name}</text>')
        for di, day in enumerate(days):
            out.append(
                f'<rect class="cell" style="animation-delay:{1000 + wi * 18}ms" x="{72 + wi * 16}" y="{732 + di * 15}" '
                f'width="12" height="12" rx="3" fill="{HEAT[heat_level(day["contributionCount"])]}"/>'
            )
    return out


def languages(langs, colors):
    out = [card(48, 868, 904, 100, 1000), '<text x="72" y="902" class="title">Languages</text>']
    if not langs:
        return out + ['<text x="72" y="938" class="legend">No language data available</text>']
    top = langs.most_common(6)
    total = sum(langs.values())
    out.append('<clipPath id="bar"><rect x="72" y="914" width="856" height="10" rx="5"/></clipPath><g clip-path="url(#bar)">')
    pos = 72.0
    for i, (name, count) in enumerate(top):
        width = 856 * count / total if i < len(top) - 1 or len(top) < len(langs) else 928 - pos
        out.append(f'<rect class="grow" x="{pos:.1f}" y="914" width="{width:.1f}" height="10" fill="{colors[name]}"/>')
        pos += width
    out.append("</g>")
    legend_x = 72
    for name, count in top:
        out.append(
            f'<circle cx="{legend_x + 5}" cy="947" r="5" fill="{colors[name]}"/>'
            f'<text x="{legend_x + 16}" y="952" class="legend">{esc(name)} <tspan class="strong">{100 * count / total:.0f}%</tspan></text>'
        )
        legend_x += 24 + 9 * len(name) + 40
    return out


def ago(pushed_at, now):
    days = (now - datetime.datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))).days
    return "today" if days < 1 else f"{days}d ago" if days < 60 else f"{days // 30}mo ago"


def projects_svg(repos, user, now):
    """Animated cards for the most recently pushed public, non-fork repositories."""
    shown = [r for r in repos if not r["isFork"] and not r["isPrivate"] and r["name"] != user][:4]
    rows = max(1, math.ceil(len(shown) / 2))
    height = 80 + rows * 134
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{height}" viewBox="0 0 1000 {height}" role="img" aria-label="Recent projects">'
        f'<style>{STYLE}</style><defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#070d1c"/><stop offset="1" stop-color="#10304a"/></linearGradient></defs>'
        f'<rect width="1000" height="{height}" rx="26" fill="url(#bg)"/>'
        '<text x="48" y="54" class="title" font-size="22">Recent projects</text>'
    ]
    if not shown:
        parts.append('<text x="48" y="100" class="legend">No public repositories yet.</text>')
    for i, repo in enumerate(shown):
        x, y = 48 + (i % 2) * 459, 80 + (i // 2) * 134
        lang = repo["primaryLanguage"] or {"name": "", "color": "#7b93ab"}
        wrapped = textwrap.wrap(repo["description"] or "No description yet.", 48)
        lines = wrapped[:2]
        if len(wrapped) > 2:
            lines[1] = textwrap.shorten(" ".join(wrapped[1:]), 48, placeholder="...")
        desc = "".join(f'<text x="{x + 22}" y="{y + 60 + n * 19}" class="legend">{esc(line)}</text>' for n, line in enumerate(lines))
        parts.append(
            f'<g class="rise" style="animation-delay:{i * 120}ms"><rect class="panel" x="{x}" y="{y}" width="445" height="120" rx="18"/>'
            f'<rect x="{x + 22}" y="{y}" width="48" height="3" rx="1.5" fill="{lang["color"] or "#7b93ab"}"/>'
            f'<text x="{x + 22}" y="{y + 34}" class="title" fill="#5eead4">{esc(repo["name"])}</text>{desc}'
            f'<circle cx="{x + 28}" cy="{y + 103}" r="5" fill="{lang["color"] or "#7b93ab"}"/>'
            f'<text x="{x + 40}" y="{y + 108}" class="tiny">{esc(lang["name"] or "Other")}</text>'
            f'<text x="{x + 423}" y="{y + 108}" text-anchor="end" class="tiny">&#9733; {repo["stargazerCount"]} · pushed {ago(repo["pushedAt"], now)}</text></g>'
        )
    parts.append("</svg>")
    return "".join(parts)


STYLE = """
text{font-family:'Segoe UI',Inter,Arial,Helvetica,sans-serif}
.panel{fill:#ffffff0d;stroke:#ffffff1f}
.label{fill:#9db4cc;font-size:15px;letter-spacing:.3px}
.value{font-size:34px;font-weight:700}
.title{fill:#fff;font-size:18px;font-weight:600}
.legend{fill:#c5d7e8;font-size:14px}.strong{fill:#fff;font-weight:600}
.tiny{fill:#7b93ab;font-size:11px}
.big{fill:#fff;font-size:26px;font-weight:700}
.mid{font-size:28px;font-weight:700}
.rise{animation:rise .8s cubic-bezier(.2,.8,.2,1) both}
.cell{animation:pop .5s ease-out both}
.arc{animation:draw 1.2s ease-out both}
.grow{animation:fade 1s ease-out 1.2s both}
.dot{animation:pulse 2s ease-in-out infinite}
.blob{animation:drift 14s ease-in-out infinite alternate}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes pop{from{opacity:0;transform:scale(.4)}to{opacity:1;transform:none}}
@keyframes draw{from{stroke-dasharray:0 var(--c)}}
@keyframes fade{from{opacity:0}to{opacity:1}}
@keyframes pulse{50%{opacity:.25}}
@keyframes drift{to{transform:translate(60px,30px)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
"""


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    user = cfg["github_username"].strip()
    token = os.getenv("GITHUB_TOKEN", "")
    if not user or user == "YOUR_GITHUB_USERNAME":
        sys.exit("Set github_username in config.json first.")
    if not token.strip():
        sys.exit("Set GITHUB_TOKEN to a valid GitHub token before generating metrics.")
    max_repos = cfg.get("max_repos", 100)
    if type(max_repos) is not int or not 1 <= max_repos <= 100:
        sys.exit("max_repos must be an integer between 1 and 100.")

    now = datetime.datetime.now(datetime.timezone.utc)
    start = now - datetime.timedelta(days=365)
    data = graphql({"login": user, "from": start.isoformat(), "to": now.isoformat(), "maxRepos": max_repos}, token)
    if not data.get("user"):
        sys.exit("GitHub user not found in GraphQL")

    start_date = two_year_start(now.date())
    date_range = f"{start_date}..{now.date()}"
    commits, commits_incomplete = search_items("commits", f"author:{user} author-date:{date_range}", "sha", token)
    pr_urls, prs_incomplete = search_items("issues", f"is:pr author:{user} created:{date_range}", "html_url", token)
    pull_requests, pr_commits = pull_request_activity(user, data["user"]["id"], start_date, now.date(), pr_urls, token)
    commits.update(pr_commits)

    c = data["user"]["contributionsCollection"]
    repos = data["user"]["repositories"]["nodes"]
    weeks = c["contributionCalendar"]["weeks"]
    days = [d for w in weeks for d in w["contributionDays"]]
    current, longest = streaks(days) if days else (0, 0)
    active = sum(1 for d in days if d["contributionCount"])
    best = max((d["contributionCount"] for d in days), default=0)

    # Weight languages by code size across non-fork repos the user has contributed to.
    langs = collections.Counter()
    colors = {}
    language_repos = data["user"]["repositoriesContributedTo"]["nodes"]
    for r in language_repos:
        if r["isFork"]:
            continue
        for edge in r["languages"]["edges"]:
            lang = edge["node"]
            langs[lang["name"]] += edge["size"]
            colors.setdefault(lang["name"], lang.get("color") or FALLBACK_COLORS[len(colors) % len(FALLBACK_COLORS)])

    activity = [c["totalCommitContributions"], c["totalPullRequestContributions"],
                c["totalPullRequestReviewContributions"], c["totalIssueContributions"]]
    stars = sum(r["stargazerCount"] for r in repos)
    metrics = [("Commits (2y, partial)", len(commits), "#2dd4bf"), ("Pull requests (2y)", pull_requests, "#60a5fa"),
               ("PR reviews (1y)", activity[2], "#a78bfa"), ("Issues (1y)", activity[3], "#f59e0b"),
               ("Contributions (1y)", c["contributionCalendar"]["totalContributions"], "#fb7185"),
               ("Repo stars*", stars, "#fde047")]

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1030" viewBox="0 0 1000 1030" role="img" aria-labelledby="t d">'
        '<title id="t">GitHub engineering metrics</title>'
        '<desc id="d">Partial commit and pull request counts over two years, contributions over 365 days, and repository languages</desc>'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#070d1c"/><stop offset="1" stop-color="#10304a"/></linearGradient>'
        '<linearGradient id="name" x1="0" x2="1"><stop stop-color="#5eead4"/><stop offset=".5" stop-color="#60a5fa"/><stop offset="1" stop-color="#c4b5fd"/></linearGradient>'
        '<radialGradient id="g1"><stop stop-color="#2dd4bf" stop-opacity=".35"/><stop offset="1" stop-color="#2dd4bf" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="g2"><stop stop-color="#8b5cf6" stop-opacity=".3"/><stop offset="1" stop-color="#8b5cf6" stop-opacity="0"/></radialGradient>'
        '<filter id="glow"><feGaussianBlur stdDeviation="3"/></filter></defs>'
        f'<style>{STYLE}</style>'
        '<rect width="1000" height="1030" rx="26" fill="url(#bg)"/>'
        '<circle class="blob" cx="150" cy="120" r="260" fill="url(#g1)"/><circle class="blob" cx="880" cy="760" r="300" fill="url(#g2)"/>',
        '<circle class="dot" cx="56" cy="62" r="5" fill="#2dd4bf"/>'
        '<text x="70" y="67" fill="#5eead4" font-size="14" letter-spacing="3">LIVE · PERIODS AS LABELED</text>'
        f'<text x="48" y="124" font-size="40" font-weight="700" fill="url(#name)">{esc(cfg["display_name"])}</text>'
        f'<text x="48" y="158" fill="#b6c9e2" font-size="19">{esc(cfg["title"])} · @{esc(user)}</text>',
    ]
    parts += stat_cards(metrics)
    parts += donut(activity, sum(activity))
    parts += streak_panel(current, longest, active, best)
    parts += calendar(weeks)
    parts += languages(langs, colors)
    search_note = "Search results incomplete" if commits_incomplete or prs_incomplete else "Commits outside indexed history and your PRs are excluded"
    parts.append(
        f'<text x="48" y="992" fill="#7b93ab" font-size="12">Commits include your PR commits · {search_note}</text>'
        f'<text x="48" y="1011" fill="#7b93ab" font-size="12">Updated {now:%Y-%m-%d %H:%M} UTC · '
        f'*Stars across up to {max_repos} recent owned repos · Private data depends on token access</text></svg>'
    )

    svg = "".join(parts)
    (ROOT / "assets" / "metrics.xml").write_text(svg, encoding="utf-8")
    (ROOT / "assets" / "metrics.svg").write_text(svg, encoding="utf-8")
    (ROOT / "assets" / "projects.svg").write_text(projects_svg(repos, user, now), encoding="utf-8")
    # GitHub proxies README images and caches them; a changing query string forces a refresh.
    readme = ROOT / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        updated = re.sub(r"\./assets/(metrics|projects)\.svg(\?v=\d+)?", rf"./assets/\1.svg?v={int(now.timestamp())}", text)
        if updated != text:
            readme.write_text(updated, encoding="utf-8")
    print("Wrote", ROOT / "assets" / "metrics.svg")


main()
