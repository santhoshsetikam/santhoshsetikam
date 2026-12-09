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

    def test_generates_assets_with_two_year_author_search(self):
        class FixedDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 2, 29, 12, 0, tzinfo=tz)

        responses = [
            io.BytesIO(json.dumps(self.graphql_response()).encode()),
            io.BytesIO(json.dumps({"total_count": 123, "incomplete_results": True}).encode()),
            io.BytesIO(json.dumps({"total_count": 45, "incomplete_results": False}).encode()),
        ]
        with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}), \
             patch("datetime.datetime", FixedDateTime), \
             patch("urllib.request.urlopen", side_effect=responses) as urlopen, \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            self.run_generator()

        self.assertEqual(urlopen.call_count, 3)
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
        pr_request = urlopen.call_args_list[2].args[0]
        commit_url = urllib.parse.urlsplit(commit_request.full_url)
        pr_url = urllib.parse.urlsplit(pr_request.full_url)
        self.assertEqual(commit_url.path, "/search/commits")
        self.assertEqual(pr_url.path, "/search/issues")
        self.assertEqual(urllib.parse.parse_qs(commit_url.query)["q"], [
            "author:example author-date:2022-02-28..2024-02-29"])
        self.assertEqual(urllib.parse.parse_qs(pr_url.query)["q"], [
            "is:pr author:example created:2022-02-28..2024-02-29"])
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
        self.assertIn("Commits (2y, indexed)", svg)
        self.assertIn("Pull requests (2y, indexed)", svg)
        self.assertIn(">123</text>", svg)
        self.assertIn(">45</text>", svg)
        self.assertIn("Search results incomplete", svg)
        self.assertIn("Activity mix (1y)", svg)
        self.assertIn("Contribution calendar (1y)", svg)
        projects = (self.root / "assets" / "projects.svg").read_text()
        ET.fromstring(projects)
        self.assertIn("A demo project", projects)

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
