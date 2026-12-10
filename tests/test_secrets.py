import os
import tempfile
import unittest
from pathlib import Path

from televault.secrets import CredentialStore


class CredentialStoreTest(unittest.TestCase):
    def test_credentials_are_outside_catalog_and_restricted(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CredentialStore(directory)
            store.put("profile-one", "secret")
            credential = Path(directory) / "profile-one.credential"
            self.assertEqual(store.get("profile-one"), "secret")
            self.assertEqual(os.stat(credential).st_mode & 0o777, 0o600)
            store.delete("profile-one")
            self.assertFalse(credential.exists())


if __name__ == "__main__":
    unittest.main()
