import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).parents[1] / "scripts" / "auto_merge_dependabot.py"
with patch.dict(os.environ, {"GITHUB_REPOSITORY": "owner/repo", "GH_TOKEN": "test"}):
    spec = importlib.util.spec_from_file_location("auto_merge_dependabot", SCRIPT)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)


def lock(version, *, wheel_host="files.pythonhosted.org", artifact_hash="old"):
    return {
        "version": 1,
        "package": [
            {
                "name": "example",
                "version": version,
                "source": {"registry": "https://pypi.org/simple"},
                "sdist": {"url": f"https://{wheel_host}/package.tar.gz", "hash": artifact_hash},
                "wheels": [{"url": f"https://{wheel_host}/package.whl", "hash": artifact_hash}],
                "dependencies": [{"name": "dependency"}],
            }
        ],
    }


class UpgradePolicyTests(unittest.TestCase):
    def test_accepts_patch_bump_with_artifact_changes(self):
        self.assertTrue(gate.valid_upgrade(lock("1.2.3"), lock("1.2.4", artifact_hash="new")))

    def test_rejects_major_or_minor_bump(self):
        for version in ("2.2.3", "1.3.0", "0.2.4"):
            with self.subTest(version=version):
                self.assertFalse(gate.valid_upgrade(lock("1.2.3"), lock(version)))

    def test_rejects_non_pypi_artifact_host(self):
        self.assertFalse(
            gate.valid_upgrade(lock("1.2.3"), lock("1.2.4", wheel_host="attacker.example"))
        )

    def test_merge_requires_current_tested_head_and_base(self):
        event = {
            "repository": {"full_name": "owner/repo"},
            "workflow_run": {
                "path": ".github/workflows/ci.yml",
                "event": "pull_request",
                "conclusion": "success",
                "actor": {"login": "dependabot[bot]"},
                "head_repository": {"full_name": "owner/repo"},
                "head_branch": "dependabot/uv/example",
                "head_sha": "old-sha",
            },
        }
        pr = {
            "number": 1,
            "user": {"login": "dependabot[bot]"},
            "draft": False,
            "base": {"ref": "main", "sha": "base-sha"},
            "head": {
                "repo": {"full_name": "owner/repo"},
                "ref": "dependabot/uv/example",
                "sha": "new-sha",
            },
        }
        with (
            patch.dict(
                os.environ, {"GITHUB_EVENT_PATH": "unused", "GITHUB_REPOSITORY": "owner/repo"}
            ),
            patch("builtins.open", unittest.mock.mock_open(read_data=json.dumps(event))),
            patch.object(gate, "api", return_value=[pr]) as api,
        ):
            gate.main()
        self.assertEqual(api.call_count, 1)
        self.assertNotIn("/merge", api.call_args[0][0])

        event["workflow_run"]["head_sha"] = "new-sha"
        responses = [[pr], {"behind_by": 0}, [{"filename": "uv.lock", "status": "modified"}]]
        for current_base in ("later-sha", "base-sha"):
            with (
                self.subTest(current_base=current_base),
                patch.dict(
                    os.environ, {"GITHUB_EVENT_PATH": "unused", "GITHUB_REPOSITORY": "owner/repo"}
                ),
                patch("builtins.open", unittest.mock.mock_open(read_data=json.dumps(event))),
                patch.object(
                    gate,
                    "api",
                    side_effect=[*responses, {"object": {"sha": current_base}}, {"merged": True}],
                ) as api,
                patch.object(gate, "lock_at", side_effect=[lock("1.2.3"), lock("1.2.4")]),
            ):
                gate.main()
            if current_base == "base-sha":
                api.assert_called_with(
                    "/repos/owner/repo/pulls/1/merge",
                    method="PUT",
                    body={"sha": "new-sha", "merge_method": "squash"},
                )
            else:
                self.assertEqual(api.call_count, 4)


if __name__ == "__main__":
    unittest.main()
