import contextlib
import datetime
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copy(ROOT / "generate.py", self.root)
        (self.root / "assets").mkdir()
        (self.root / "config.json").write_text(json.dumps({
            "github_username": "example",
            "display_name": "Example & Co",
            "title": "Engineer",
            "max_repos": 3,
        }))

    def run_generator(self):
        with contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(self.root / "generate.py"), run_name="__main__")

    def graphql_response(self):
        return {"data": {"user": {
            "id": "user-1",
            "contributionsCollection": {
                "totalCommitContributions": 5,
                "totalPullRequestContributions": 2,
                "totalIssueContributions": 1,
                "totalPullRequestReviewContributions": 3,
                "restrictedContributionsCount": 0,
                "contributionCalendar": {"totalContributions": 11, "weeks": [{"contributionDays": [
                    {"date": "2026-01-01", "contributionCount": 0},
                    {"date": "2026-01-02", "contributionCount": 4},
                    {"date": "2026-01-03", "contributionCount": 7}]}]},
            },
            "repositories": {"nodes": [
                {"name": "demo", "description": "A demo project", "isPrivate": False, "isFork": False,
                 "pushedAt": "2026-01-01T00:00:00Z", "stargazerCount": 7,
                 "primaryLanguage": {"name": "Python", "color": "#3572A5"},
                 "languages": {"edges": [
                     {"size": 900, "node": {"name": "Python", "color": "#3572A5"}},
                     {"size": 100, "node": {"name": "HTML", "color": "#e34c26"}}]}},
            ]},
            "repositoriesContributedTo": {"nodes": [
                {"isFork": False, "languages": {"edges": [
                    {"size": 900, "node": {"name": "Kotlin", "color": "#A97BFF"}},
                    {"size": 100, "node": {"name": "JavaScript", "color": "#F1E05A"}}]}},
                {"isFork": True, "languages": {"edges": [
                    {"size": 1000, "node": {"name": "Python", "color": "#3572A5"}}]}},
            ]},
        }}}

    def test_generates_assets_with_paginated_pr_commits(self):
        class FixedDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 2, 29, 12, 0, tzinfo=tz)

        def entry(oid, user="user-1", date="2023-01-01T00:00:00Z"):
            return {"commit": {"oid": oid, "authoredDate": date, "author": {"user": {"id": user}}}}

        def connection(nodes, cursor=None):
            return {"nodes": nodes, "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}}

        first_pr = {"id": "pr-1", "url": "https://github.com/acme/demo/pull/1",
                    "createdAt": "2024-01-01T00:00:00Z", "commits": connection([
            entry("shared"), entry("pr-only"), entry("other", "other-user"),
            entry("old", date="2022-02-27T23:59:59Z")], "more-commits")}
        second_pr = {"id": "pr-2", "url": "https://github.com/acme/demo/pull/2", "createdAt": "2023-01-01T00:00:00Z",
                     "commits": connection([entry("pr-only")])}
        third_pr = {"id": "pr-3", "url": "https://github.com/acme/demo/pull/3", "createdAt": "2023-01-01T00:00:00Z",
                    "commits": connection([entry("search-pr-only")])}
        responses = [
            io.BytesIO(json.dumps(self.graphql_response()).encode()),
            io.BytesIO(json.dumps({"total_count": 2, "incomplete_results": True,
                                   "items": [{"sha": "shared"}, {"sha": "search-only"}]}).encode()),
            io.BytesIO(json.dumps({"total_count": 2, "incomplete_results": False,
                                   "items": [{"html_url": first_pr["url"]}, {"html_url": third_pr["url"]}]}).encode()),
            io.BytesIO(json.dumps({"data": {"user": {"pullRequests": connection([first_pr], "more-prs")}}}).encode()),
            io.BytesIO(json.dumps({"data": {"node": {"commits": connection([entry("next-page")])}}}).encode()),
            io.BytesIO(json.dumps({"data": {"user": {"pullRequests": connection([second_pr])}}}).encode()),
            io.BytesIO(json.dumps({"data": {"repository": {"pullRequest": third_pr}}}).encode()),
        ]
        with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}), \
             patch("datetime.datetime", FixedDateTime), \
             patch("urllib.request.urlopen", side_effect=responses) as urlopen, \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            self.run_generator()

        self.assertEqual(urlopen.call_count, 7)
        request = urlopen.call_args_list[0].args[0]
        self.assertEqual(request.full_url, "https://api.github.com/graphql")
        query = json.loads(request.data)["query"]
        self.assertEqual(json.loads(request.data)["variables"]["maxRepos"], 3)
        depth = 0
        for character in query:
            if character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                self.assertGreaterEqual(depth, 0, "GraphQL query has an extra closing brace")
        self.assertEqual(depth, 0, "GraphQL query has an unclosed selection")
        self.assertIn("repositoriesContributedTo", query)
        self.assertIn("contributionTypes:[COMMIT,PULL_REQUEST]", query)
        self.assertIn("languages(first:100", query)
        commit_request = urlopen.call_args_list[1].args[0]
        pr_request = urlopen.call_args_list[3].args[0]
        commit_url = urllib.parse.urlsplit(commit_request.full_url)
        self.assertEqual(commit_url.path, "/search/commits")
        self.assertEqual(pr_request.full_url, "https://api.github.com/graphql")
        self.assertEqual(urllib.parse.parse_qs(commit_url.query)["q"], [
            "author:example author-date:2022-02-28..2024-02-29"])
        self.assertEqual(json.loads(urlopen.call_args_list[4].args[0].data)["variables"],
                         {"id": "pr-1", "cursor": "more-commits"})
        self.assertEqual(json.loads(urlopen.call_args_list[5].args[0].data)["variables"]["cursor"], "more-prs")
        self.assertEqual(json.loads(urlopen.call_args_list[6].args[0].data)["variables"],
                         {"owner": "acme", "name": "demo", "number": 3})
        for call in (urlopen.call_args_list[3], urlopen.call_args_list[4], urlopen.call_args_list[6]):
            graphql_query = json.loads(call.args[0].data)["query"]
            self.assertEqual(graphql_query.count("{"), graphql_query.count("}"))
        self.assertIn("GitHub commits search returned incomplete results", errors.getvalue())
        svg = (self.root / "assets" / "metrics.svg").read_text()
        self.assertEqual(svg, (self.root / "assets" / "metrics.xml").read_text())
        ET.fromstring(svg)
        self.assertIn("Example &amp; Co", svg)
        language_section = svg[svg.index('<text x="72" y="902" class="title">Languages</text>'):]
        self.assertIn("Kotlin", language_section)
        self.assertIn("JavaScript", language_section)
        self.assertNotIn("Python", language_section)
        self.assertNotIn("HTML", language_section)
        self.assertIn('>Kotlin <tspan class="strong">90%', language_section)
        self.assertIn('>JavaScript <tspan class="strong">10%', language_section)
        self.assertIn(">7</text>", svg)
        self.assertIn(">2d</text>", svg)
        self.assertIn(">90%</tspan>", svg)
        self.assertIn("Commits (2y, partial)", svg)
        self.assertIn("Pull requests (2y)", svg)
        self.assertIn('class="value" fill="#2dd4bf">5</text>', svg)
        self.assertIn('class="value" fill="#60a5fa">3</text>', svg)
        self.assertIn("Search results incomplete", svg)
        self.assertIn("Activity mix (1y)", svg)
        self.assertIn("Contribution calendar (1y)", svg)
        projects = (self.root / "assets" / "projects.svg").read_text()
        ET.fromstring(projects)
        self.assertIn("A demo project", projects)

    def test_search_pages_and_stops_at_old_pull_requests(self):
        class FixedDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 2, 29, 12, 0, tzinfo=tz)

        responses = [
            io.BytesIO(json.dumps(self.graphql_response()).encode()),
            io.BytesIO(json.dumps({"total_count": 101, "incomplete_results": False,
                                   "items": [{"sha": f"sha-{i}"} for i in range(100)]}).encode()),
            io.BytesIO(json.dumps({"total_count": 101, "incomplete_results": False,
                                   "items": [{"sha": "sha-100"}]}).encode()),
            io.BytesIO(json.dumps({"total_count": 0, "incomplete_results": False, "items": []}).encode()),
            io.BytesIO(json.dumps({"data": {"user": {"pullRequests": {
                "nodes": [{"id": "old-pr", "createdAt": "2022-02-27T23:59:59Z"}],
                "pageInfo": {"hasNextPage": True, "endCursor": "older"},
            }}}}).encode()),
        ]
        with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}), \
             patch("datetime.datetime", FixedDateTime), \
             patch("urllib.request.urlopen", side_effect=responses) as urlopen:
            self.run_generator()
        self.assertEqual(urlopen.call_count, 5)
        query = urllib.parse.urlsplit(urlopen.call_args_list[2].args[0].full_url).query
        self.assertEqual(urllib.parse.parse_qs(query)["page"], ["2"])
        svg = (self.root / "assets" / "metrics.svg").read_text()
        self.assertIn('class="value" fill="#2dd4bf">101</text>', svg)
        self.assertIn('class="value" fill="#60a5fa">0</text>', svg)

    def test_invalid_search_response_does_not_overwrite_assets(self):
        svg = self.root / "assets" / "metrics.svg"
        svg.write_text("existing")
        responses = [
            io.BytesIO(json.dumps(self.graphql_response()).encode()),
            io.BytesIO(json.dumps({"total_count": 12}).encode()),
        ]
        with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}), \
             patch("urllib.request.urlopen", side_effect=responses), \
             self.assertRaisesRegex(RuntimeError, "Invalid GitHub commits search response"):
            self.run_generator()
        self.assertEqual(svg.read_text(), "existing")

    def test_missing_token_fails_without_overwriting_assets(self):
        svg = self.root / "assets" / "metrics.svg"
        svg.write_text("existing")
        with patch.dict(os.environ, {"GITHUB_TOKEN": ""}), \
             patch("urllib.request.urlopen") as urlopen, \
             self.assertRaisesRegex(SystemExit, "Set GITHUB_TOKEN"):
            self.run_generator()
        urlopen.assert_not_called()
        self.assertEqual(svg.read_text(), "existing")

    def test_graphql_error_does_not_overwrite_assets(self):
        svg = self.root / "assets" / "metrics.svg"
        svg.write_text("existing")
        response = io.BytesIO(json.dumps({"errors": [{"message": "Bad credentials"}]}).encode())
        with patch.dict(os.environ, {"GITHUB_TOKEN": "invalid"}), \
             patch("urllib.request.urlopen", return_value=response), \
             self.assertRaisesRegex(RuntimeError, "Bad credentials"):
            self.run_generator()
        self.assertEqual(svg.read_text(), "existing")


    def test_unauthorized_token_gives_clear_error(self):
        error = urllib.error.HTTPError("https://api.github.com/graphql", 401, "Unauthorized", {}, None)
        with patch.dict(os.environ, {"GITHUB_TOKEN": "revoked"}), \
             patch("urllib.request.urlopen", side_effect=error), \
             self.assertRaisesRegex(SystemExit, "PROFILE_METRICS"):
            self.run_generator()


if __name__ == "__main__":
    unittest.main()
