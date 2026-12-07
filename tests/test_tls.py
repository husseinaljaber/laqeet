"""Every reader checks TLS certificates: no `verify=False` anywhere in the app."""
import pathlib
import re


def test_no_tls_verification_bypass():
    root = pathlib.Path(__file__).resolve().parent.parent
    bad = [f"{p.relative_to(root)}:{i}" for p in list((root / "app").rglob("*.py")) + list((root / "tools").rglob("*.py"))
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"\bverify\s*=\s*False\b", line)]
    assert not bad, bad
