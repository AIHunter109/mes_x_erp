import contextlib
import io
import unittest
from unittest.mock import patch

import mesbox


class FakeErp:
    def __init__(self, user):
        self.user = user
        self.updates = []
        self.inserts = []

    def exists(self, doctype, name):
        return True

    def doc(self, doctype, name):
        return self.user

    def update(self, doctype, name, data):
        self.updates.append(data)
        if "new_password" in data:
            raise mesbox.HttpError(417, "<div>This is similar to a commonly used password.</div>", "/User")

    def insert(self, data):
        self.inserts.append(data.copy())
        if "new_password" in data:
            raise mesbox.HttpError(417, "<div>This is similar to a commonly used password.</div>", "/User")


class EnsureErpAccountTests(unittest.TestCase):
    def test_password_policy_rejection_warns_after_roles_are_updated(self):
        erp = FakeErp({"roles": [], "enabled": 0, "user_type": "Website User"})
        output = io.StringIO()
        with patch.object(mesbox, "erp_password_ok", return_value=False), contextlib.redirect_stdout(output):
            mesbox.ensure_erp_account(erp, {}, "admin@example.com", "MES", "Admin",
                                      ["Manufacturing User"], "Password123!")

        self.assertEqual(erp.updates[0]["roles"], [{"role": "Manufacturing User"}])
        self.assertEqual(erp.updates[1], {"new_password": "Password123!"})
        self.assertIn("WARN  ERPNext rejected the requested password", output.getvalue())

    def test_new_account_is_created_without_a_rejected_password(self):
        erp = FakeErp(None)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            mesbox.ensure_erp_account(erp, {}, "new@example.com", "MES", "Operator",
                                      ["Manufacturing User"], "Password123!")

        self.assertEqual(len(erp.inserts), 2)
        self.assertIn("new_password", erp.inserts[0])
        self.assertNotIn("new_password", erp.inserts[1])
        self.assertIn("WARN  ERPNext rejected the requested password", output.getvalue())

    def test_other_http_417_errors_still_raise(self):
        erp = FakeErp({"roles": [], "enabled": 1, "user_type": "System User"})
        erp.update = lambda *args: (_ for _ in ()).throw(
            mesbox.HttpError(417, "<div>Some unrelated validation failed.</div>", "/User"))
        with patch.object(mesbox, "erp_password_ok", return_value=False):
            with self.assertRaises(mesbox.HttpError):
                mesbox.ensure_erp_account(erp, {}, "admin@example.com", "MES", "Admin",
                                          [], "Password123!")


if __name__ == "__main__":
    unittest.main()
