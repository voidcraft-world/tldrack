"""Run Gitleaks on tracked working files. Only rule, path and line may leave the scanner."""

import hashlib
import json
from collections import Counter
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


def snapshot(root, destination):
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=root)
    count = 0
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        meta, raw_path = entry.split(b"\t", 1)
        mode, _, stage = meta.split()
        name = os.fsdecode(raw_path)
        source = root / name
        if stage != b"0" or mode == b"160000" or source.parent.resolve() != source.parent:
            raise ValueError("unsupported index or linked parent")
        try:
            kind = source.lstat().st_mode
        except FileNotFoundError:
            continue
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(kind):
            target.write_bytes(os.fsencode(os.readlink(source)))
        elif stat.S_ISREG(kind):
            shutil.copyfile(source, target)
        else:
            raise ValueError("unsupported file")
        count += 1
    if not count:
        raise ValueError("empty checkout")
    return count


def unexpected(tree, rows, baseline):
    # Match a reviewed fixture by path, rule and full line. Moving it vertically is harmless.
    allowed = Counter(baseline)
    for row in rows:
        name, number = row["File"], row["StartLine"]
        source = tree / name
        if not source.resolve().is_relative_to(tree.resolve()) or number < 1:
            raise ValueError("invalid report location")
        line = source.read_bytes().split(b"\n")[number - 1].rstrip(b"\r")
        key = f"{name} {row['RuleID']} {hashlib.sha256(line).hexdigest()}"
        if allowed[key] > 0 and row["EndLine"] == number:
            allowed[key] -= 1
        else:
            yield row


def main():
    try:
        with tempfile.TemporaryDirectory() as temp:
            tree = Path(temp) / "source"
            count = snapshot(Path.cwd(), tree)
            config = Path(temp) / "rules.toml"
            config.write_text("[extend]\nuseDefault = true\n")
            ignore = Path(temp) / "empty"
            ignore.touch()
            result = subprocess.run(
                [
                    "gitleaks",
                    "dir",
                    "--config",
                    str(config),
                    "--redact",
                    "--no-banner",
                    "--ignore-gitleaks-allow",
                    "--gitleaks-ignore-path",
                    str(ignore),
                    "--report-format",
                    "json",
                    "--report-path",
                    "-",
                    "--exit-code",
                    "10",
                    ".",
                ],
                cwd=tree,
                capture_output=True,
                check=False,
                env={"PATH": os.environ["PATH"]},
            )
            if result.returncode not in (0, 10):
                raise ValueError("scanner failed")
            rows = json.loads(result.stdout)
            if not isinstance(rows, list) or bool(rows) != (result.returncode == 10):
                raise ValueError("invalid scan result")
            baseline = Path("tests/gitleaks-baseline.json")
            rows = list(unexpected(tree, rows, json.loads(baseline.read_text())))
            for row in rows:
                print("Gitleaks", json.dumps([row["RuleID"], row["File"], row["StartLine"]]))
            print(f"Gitleaks checked {count} tracked files, {len(rows)} findings")
            return int(bool(rows))
    except (IndexError, OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        print("Secret scan incomplete. Check the Git checkout and Gitleaks installation.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
