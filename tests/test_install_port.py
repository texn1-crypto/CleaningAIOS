"""Run install.sh with an isolated PATH and no real services."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


INSTALL = Path(__file__).resolve().parents[1] / "install.sh"


class InstallPortTest(unittest.TestCase):
    def run_installer(self, binding):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text("WEB_PORT=8123\n")
            for name in ("seq", "tail"):
                (root / name).symlink_to(shutil.which(name))
            for name, body in {
                "docker": 'if [ "$*" = "compose port web 8000" ]; then echo "$BINDING"; fi',
                "curl": 'echo "$*" >> probes',
                "sleep": "exit 0",
            }.items():
                command = root / name
                command.write_text("#!/bin/sh\n" + body + "\n")
                command.chmod(0o700)
            result = subprocess.run(
                ["/bin/bash", str(INSTALL)],
                cwd=root,
                env={"PATH": directory, "BINDING": binding},
                capture_output=True,
                text=True,
                timeout=10,
            )
            probes = root / "probes"
            return result, probes.read_text().splitlines() if probes.exists() else []

    def test_reads_published_port_when_web_port_only_in_dotenv(self):
        result, calls = self.run_installer("0.0.0.0:8123")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("http://127.0.0.1:8123/health", calls[0].split())

    def test_prefers_actual_mapping_to_dotenv(self):
        result, calls = self.run_installer("0.0.0.0:8000\n[::]:8000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("http://127.0.0.1:8000/health", calls[0].split())

    def test_invalid_binding_never_probes_default_port(self):
        for binding in ("", "8123", "0.0.0.0:bad", "0.0.0.0:0", "0.0.0.0:65536"):
            with self.subTest(binding=binding):
                result, calls = self.run_installer(binding)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
