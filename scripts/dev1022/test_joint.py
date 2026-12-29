"""Offline checks for the disposable Stage A registration."""

import json
import secrets
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import joint


class RegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.keys = {
            k: secrets.token_hex(32)
            for k in (
                "PDB",
                "FDB",
                "AUTH",
                "CIPHER",
                "CONTROL",
                "KERNEL",
                "LOGIN",
                "REVERSE",
            )
        }
        self.before = joint.settings(False, self.keys)
        self.after = joint.settings(True, self.keys)

    def test_down_requires_local_startup(self) -> None:
        with TemporaryDirectory() as directory:
            location = joint.Path(directory) / "scripts" / "dev1022"
            with (
                patch.object(joint, "HERE", location),
                patch("sys.argv", ["joint", "down"]),
                patch.object(joint, "compose") as command,
            ):
                with self.assertRaisesRegex(SystemExit, "Refusing cleanup"):
                    joint.main()
                command.assert_not_called()

    def test_existing_scope_and_projections(self) -> None:
        before = json.loads(self.before["JOINT_PRIVATE"])
        after = json.loads(self.after["JOINT_PRIVATE"])
        self.assertTrue(before == after[:-1])
        self.assertEqual(before[0]["consumer_id"], "platform-kernel")
        fixture = json.loads(joint.FIXTURE.read_text())
        self.assertEqual(
            before[0]["allowed_products"],
            [p["product_id"] for p in fixture["products"]],
        )
        for env in (self.before, self.after):
            expected = [
                {
                    "consumer_id": item["consumer_id"],
                    "callback_url": item["callback_url"],
                }
                for item in json.loads(env["JOINT_PRIVATE"])
            ]
            self.assertTrue(expected == json.loads(env["JOINT_PUBLIC"]))
            self.assertFalse(
                any(value in env["JOINT_PUBLIC"] for value in self.keys.values())
            )

    def test_login_only_and_key_direction(self) -> None:
        fit = json.loads(self.after["JOINT_PRIVATE"])[-1]
        self.assertEqual(fit["consumer_id"], "fitcheck")
        self.assertEqual(fit["technical_source_id"], "fitcheck")
        self.assertEqual(fit["allowed_products"], [])
        self.assertEqual(
            fit["permissions"],
            ["backend-session:exchange", "backend-session:introspect"],
        )
        self.assertEqual(
            fit["callback_url"], fit["backend_base_url"] + "/auth/portal/callback"
        )
        self.assertTrue(
            fit["backend_to_portal_current_secret"] == self.after["JOINT_LOGIN"]
        )
        self.assertTrue(fit["portal_to_backend_current_secret"] == self.keys["REVERSE"])
        self.assertFalse(self.keys["CIPHER"] in self.after["JOINT_PRIVATE"])


if __name__ == "__main__":
    unittest.main()
