"""Tests for scripts/kubeconfig-rewrite. Run: python3 -m unittest discover -s scripts/tests

The rewritten file is a cluster-admin credential. These pin down that it
points at the right server under the right name, that it can't be read by
other users, and that anything but the shape k3s writes is refused rather
than half-rewritten.
"""

import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
_loader = importlib.machinery.SourceFileLoader("kubeconfig_rewrite", str(ROOT / "scripts" / "kubeconfig-rewrite"))
_spec = importlib.util.spec_from_loader("kubeconfig_rewrite", _loader)
kr = importlib.util.module_from_spec(_spec)
_loader.exec_module(kr)

# The shape k3s writes, with made-up credentials.
K3S_KUBECONFIG = {
    "apiVersion": "v1",
    "kind": "Config",
    "preferences": {},
    "clusters": [{"name": "default", "cluster": {
        "certificate-authority-data": "Q0EtREFUQQ==",
        "server": "https://127.0.0.1:6443"}}],
    "users": [{"name": "default", "user": {
        "client-certificate-data": "Q0VSVC1EQVRB",
        "client-key-data": "S0VZLURBVEE="}}],
    "contexts": [{"name": "default", "context": {"cluster": "default", "user": "default"}}],
    "current-context": "default",
}


def k3s_config():
    return copy.deepcopy(K3S_KUBECONFIG)


class RewriteTests(unittest.TestCase):
    def test_points_at_the_server_and_renames_everything(self):
        out = kr.rewrite(k3s_config(), "192.0.2.10", "pi-rack")
        self.assertEqual(out["clusters"][0]["cluster"]["server"], "https://192.0.2.10:6443")
        self.assertEqual([out[k][0]["name"] for k in ("clusters", "users", "contexts")], ["pi-rack"] * 3)
        self.assertEqual(out["contexts"][0]["context"], {"cluster": "pi-rack", "user": "pi-rack"})
        self.assertEqual(out["current-context"], "pi-rack")

    def test_keeps_the_credentials_and_ca(self):
        out = kr.rewrite(k3s_config(), "192.0.2.10", "pi-rack")
        self.assertEqual(out["users"][0]["user"], K3S_KUBECONFIG["users"][0]["user"])
        self.assertEqual(out["clusters"][0]["cluster"]["certificate-authority-data"], "Q0EtREFUQQ==")

    def test_ipv6_and_hostnames(self):
        self.assertEqual(kr.server_url("2001:db8::10"), "https://[2001:db8::10]:6443")
        self.assertEqual(kr.server_url("node1.example.test"), "https://node1.example.test:6443")
        for bad in ("", "a b", "host/evil", "https://x", "-lead.example.test"):
            with self.assertRaises(ValueError, msg=bad):
                kr.server_url(bad)

    def test_refuses_shapes_k3s_does_not_write(self):
        def changed(mutate):
            c = k3s_config()
            mutate(c)
            return c

        cases = {
            "server not on loopback": changed(lambda c: c["clusters"][0]["cluster"].update(server="https://203.0.113.5:6443")),
            "second cluster": changed(lambda c: c["clusters"].append(copy.deepcopy(c["clusters"][0]))),
            "renamed user": changed(lambda c: c["users"][0].update(name="admin")),
            "context uses another user": changed(lambda c: c["contexts"][0]["context"].update(user="other")),
            "different current-context": changed(lambda c: c.update({"current-context": "other"})),
            "not a kubeconfig": {"kind": "Secret"},
            "empty file": None,
        }
        for label, config in cases.items():
            with self.subTest(label), self.assertRaises(kr.ShapeError):
                kr.rewrite(config, "192.0.2.10", "pi-rack")


class MainTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.dir.name, "k3s.yaml")
        self.dst = os.path.join(self.dir.name, "out.yaml")

    def tearDown(self):
        self.dir.cleanup()

    def run_main(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = kr.main(["kubeconfig-rewrite", *args])
        return code, err.getvalue()

    def write_src(self, text):
        with open(self.src, "w", encoding="utf-8") as f:
            f.write(text)

    def test_output_is_private_even_with_a_permissive_umask(self):
        self.write_src(yaml.safe_dump(K3S_KUBECONFIG))
        old = os.umask(0o022)
        try:
            code, _ = self.run_main(self.src, self.dst, "192.0.2.10", "pi-rack")
        finally:
            os.umask(old)
        self.assertEqual(code, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.dst).st_mode), 0o600)
        with open(self.dst, encoding="utf-8") as f:
            self.assertEqual(yaml.safe_load(f)["current-context"], "pi-rack")

    def test_existing_output_file_is_made_private(self):
        self.write_src(yaml.safe_dump(K3S_KUBECONFIG))
        with open(self.dst, "w") as f:
            f.write("old")
        os.chmod(self.dst, 0o644)
        code, _ = self.run_main(self.src, self.dst, "192.0.2.10", "pi-rack")
        self.assertEqual(code, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.dst).st_mode), 0o600)

    def test_errors_never_echo_the_credentials(self):
        # Parser error messages can quote the input (PyYAML does for string
        # input, and may for files in future versions), so only the error's
        # type may be printed. Simulate a message that quotes the key.
        self.write_src(yaml.safe_dump(K3S_KUBECONFIG))
        quoting = yaml.YAMLError("bad value near 'client-key-data: S0VZLURBVEE='")
        with mock.patch.object(kr.yaml, "safe_load", side_effect=quoting):
            code, err = self.run_main(self.src, self.dst, "192.0.2.10", "pi-rack")
        self.assertEqual(code, 1)
        self.assertIn("YAMLError", err)
        self.assertNotIn("S0VZLURBVEE", err)
        self.assertFalse(os.path.exists(self.dst))

    def test_unexpected_shape_writes_nothing(self):
        c = k3s_config()
        c["clusters"][0]["cluster"]["server"] = "https://203.0.113.5:6443"
        self.write_src(yaml.safe_dump(c))
        code, err = self.run_main(self.src, self.dst, "192.0.2.10", "pi-rack")
        self.assertEqual(code, 1)
        self.assertIn("server", err)
        self.assertFalse(os.path.exists(self.dst))

    def test_usage_errors(self):
        self.assertEqual(self.run_main()[0], 2)
        self.assertEqual(self.run_main(self.src, self.dst, "192.0.2.10", "Bad Name")[0], 2)
        self.assertEqual(self.run_main(self.src, self.dst, "not an address", "pi-rack")[0], 2)


if __name__ == "__main__":
    unittest.main()
