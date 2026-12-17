"""Tracked-file evidence for the advisory maintenance report. Never import the project under review.

Only identifiers and locations enter the report, never environment values, comment text or CLI arguments.
"""

from __future__ import annotations

import ast
import io
import os
import re
import subprocess
import tokenize
import tomllib
import warnings
from datetime import date, datetime, timezone
from pathlib import Path

from duplication import marker_expiry
from repository_scan import SOURCE

ASSETS = (".css", ".svg", ".webp", ".png", ".jpeg", ".jpg", ".gif", ".ico", ".woff", ".woff2", ".ttf")
DOCS = (".md", ".mdx")
CODE = (*SOURCE, ".tsx", ".sh", ".cjs", ".css")
ENV = re.compile(r"\bTLDRACK_[A-Z0-9_]+\b")
TODO = re.compile(r"(?:^|\s)(?:#|//|/\*|\*)\s*(TODO|FIXME)\b")
BRIDGE = "bridge/tldrack/"
SETTINGS = BRIDGE + "settings.py"
FEATURES = BRIDGE + "features.py"
Rows = list[tuple[str, str]]


def git(root, *args):
    return os.fsdecode(subprocess.check_output(["git", *args], cwd=root))


def comment_lines(path, text):
    if path.endswith(".py"):
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                yield tok.start[0], tok.string
    else:
        yield from enumerate(text.splitlines(), 1)


def history(root, sources, today):
    """Use the current line's last edit, not the file's most recent commit."""
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=root, capture_output=True, check=False).returncode:
        return None, None
    commits = git(root, "log", "--first-parent", "-51", "--format=%H").splitlines()
    if len(commits) < 2:
        return None, None
    stale, growth = [], []
    delta = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--numstat", "-z", commits[-1], commits[0])
    for record in delta.split("\0"):
        if record:
            added, deleted, path = record.split("\t", 2)
            if path in sources and added.isdigit() and (change := int(added) - int(deleted)) >= 200:
                size = len(sources[path].splitlines())
                if size >= 500:
                    count = len(commits) - 1
                    growth.append((path, f"+{change} lines · {size} now · {count} commit{'s' if count != 1 else ''}"))
    tracked = set(git(root, "ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0"))
    for path, text in sources.items():
        if path not in tracked or not ("TODO" in text or "FIXME" in text):
            continue
        markers = {i: m[1] for i, line in comment_lines(path, text) if (m := TODO.search(line))}
        if not markers:
            continue
        blame = git(root, "blame", "--no-textconv", "--line-porcelain", "--", path)
        times = re.findall(r"^committer-time (\d+)$", blame, re.MULTILINE)
        for number, marker in markers.items():
            age = today - datetime.fromtimestamp(int(times[number - 1]), timezone.utc).date()
            if age.days >= 90:
                stale.append((f"{path}:{number}", f"{marker} last edited {age.days} days ago"))
    return stale, growth


def settings_drift(tree, docs):
    """Compare the dataclass to its operator table and the README's inline settings examples."""
    settings = next((x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == "Settings"), None)
    if not settings:
        return None
    fields = {s.target.id for s in settings.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)}
    table = set(re.findall(r"(?m)^\s*\|\s*`(\w+)`\s*\|", ast.get_docstring(tree) or ""))
    rows = [(SETTINGS, f"{key} absent from settings table") for key in sorted(fields - table)]
    rows.extend((SETTINGS, f"{key} absent from Settings") for key in sorted(table - fields))
    for i, line in enumerate(docs.get("bridge/README.md", "").splitlines(), 1):
        if m := re.search(r'settings\.json[^"]*"(\w+)"\s*:', line):
            if m[1] not in fields:
                rows.append((f"bridge/README.md:{i}", f"Unknown setting {m[1]}"))
    return rows


def identifier(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def switches(tree, calls):
    """Bridge switches are consumed by FeatureSwitches.on(KEY). Plugins register dynamically."""
    rows = []
    for node in tree.body:
        if isinstance(node, (ast.AnnAssign, ast.Assign)) and node.value:
            target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
            if identifier(target) != "BRIDGE_FEATURES":
                continue
            for call in ast.walk(node.value):
                if isinstance(call, ast.Call) and identifier(call.func) == "Feature" and call.args:
                    key = identifier(call.args[0])
                    if key.isidentifier() and key not in calls:
                        rows.append((f"{FEATURES}:{call.lineno}", f"{key} has no static .on() consumer"))
            return rows
    return None


def option_flags(node):
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and identifier(call.func) == "option":
            for arg in call.args:
                yield from re.findall(r"--[\w-]+", identifier(arg))


def click_commands(tree, commands, groups):
    """Each Click group is declared before its children. External commands use top-level Click decorators."""
    parents = {"click": (), "main": ()}
    aliases = {
        node.name: set(option_flags(node))
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.endswith("_option")
    }
    for fn in tree.body:
        if isinstance(fn, ast.Assign):
            aliases[identifier(fn.targets[0])] = set(option_flags(fn.value))
        if not isinstance(fn, ast.FunctionDef):
            continue
        flags = {"--help"}
        decorators = [d for d in fn.decorator_list if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)]
        for dec in fn.decorator_list:
            flags.update(aliases.get(identifier(dec), ()) if isinstance(dec, ast.Name) else option_flags(dec))
        for d in decorators:
            parent = identifier(d.func.value)
            if d.func.attr not in {"command", "group"} or parent not in parents:
                continue
            name = identifier(d.args[0]) if d.args else next((identifier(k.value) for k in d.keywords if k.arg == "name"), "")
            name = name or re.sub(r"_(?:cmd|command|grp|group)$", "", fn.name).replace("_", "-")
            key = () if fn.name == "main" else (*parents[parent], name)
            if d.func.attr == "group":
                parents[fn.name] = key
                groups.add(key)
            commands[key] = flags


def cli_drift(commands, groups, docs):
    if () not in commands:
        return None
    rows = []
    for path, text in docs.items():
        fenced = False
        for number, line in enumerate(text.splitlines(), 1):
            if re.match(r"^\s*(?:`{3}|~~~)", line):
                fenced = not fenced
                continue
            examples = re.findall(r"`tldrack ([^`]+)`", line)
            if fenced and (match := re.match(r"^\s*(?:\$ )?tldrack (.*)", line)):
                examples.append(match[1])
            for example in examples:
                words = re.split(r"[#|;&]", example, maxsplit=1)[0].replace("[", "").replace("]", "").split()
                key = ()
                for word in words:
                    if word == "--" or key in {("repo",), ("laya",)}:
                        break  # The remaining arguments are forwarded to a separate CLI.
                    if key in groups and re.fullmatch(r"[a-z][a-z0-9-]*", word):
                        key = (*key, word)
                        if key not in commands:
                            rows.append((f"{path}:{number}", "Unknown command " + " ".join(key)))
                            break
                    elif word.startswith("--"):
                        flag = word.partition("=")[0]
                        if re.fullmatch(r"--[\w-]+", flag) and flag not in commands[key]:
                            rows.append((f"{path}:{number}", f"Unknown option {flag} on {' '.join(key) or 'tldrack'}"))
                        if key in groups:
                            break  # A following word might be an option value.
    return rows


def python_tests(path, tree, duplicates, skips):
    for scope in [tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))]:
        declared = {}
        for node in scope.body:
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)) and node.name.startswith(
                ("test_", "Test")
            ):
                if node.name in declared:
                    duplicates.append((f"{path}:{node.lineno}", f"{node.name} shadows line {declared[node.name]}"))
                declared[node.name] = node.lineno
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr in {"skip", "skipif", "skipIf", "skipUnless", "xfail", "expectedFailure", "importorskip"}
            and identifier(node.value) in {"pytest", "mark", "unittest"}
        ):
            skips.append((f"{path}:{node.lineno}", node.attr))


def other_tests(path, text, duplicates, skips):
    suites = {}
    declared = {}
    for number, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*@Ignore\b", line):
            skips.append((f"{path}:{number}", "@Ignore"))
        test = re.match(r"(\s*)(it|test|describe)(?:\.(skip|todo))?\(\s*(['\"])(.*?)\4", line)
        if not test:
            continue
        indent = len(test[1])
        suites = {depth: n for depth, n in suites.items() if depth < indent}
        key = (*suites.values(), test[5])
        if key in declared:
            duplicates.append((f"{path}:{number}", f"Same test label as line {declared[key]}"))
        declared[key] = number
        if test[2] == "describe":
            suites[indent] = number
        if test[3] or re.search(r"\b(skip|todo)\s*:", line[test.end() :]):
            skips.append((f"{path}:{number}", test[3] or "skip/todo option"))


def expired_exceptions(texts, today):
    rows = []
    for path, text in texts.items():
        if path == "osv-scanner.toml":
            for index, entry in enumerate(tomllib.loads(text).get("IgnoredVulns", []), 1):
                try:
                    until = date.fromisoformat(str(entry.get("ignoreUntil", ""))[:10])
                except ValueError:
                    rows.append((path, f"Advisory exception {index} needs a valid expiry date"))
                else:
                    if until < today:
                        rows.append((path, f"Advisory exception {index} expired {until}"))
        if re.search(r"\buntil[:\s]\s*\d{4}", text):
            for number, line in comment_lines(path, text):
                if re.search(r"(?:^|\s)(?:#|//|/\*|<!--)\s*(dupe-ok|jscpd:ignore|noqa|type:\s*ignore)\b", line):
                    until = marker_expiry(line)
                    if until and until < today:
                        rows.append((f"{path}:{number}", f"Exception expired {until.isoformat()}"))
    return rows


def inventory(root: Path) -> dict[str, Rows | None]:
    root = root.resolve()
    files = sorted(set(git(root, "ls-files", "-z").split("\0")) - {""})
    texts = {}
    assets = []
    for path in files:
        file = root / path
        if "vendor" in Path(path).parts or file.resolve() != file or not file.is_file():
            continue
        if path.endswith(ASSETS):
            assets.append(path)
        if path.endswith((*CODE, *DOCS, ".html", ".xml", ".json", ".toml", ".yml", ".yaml")):
            texts[path] = file.read_text(encoding="utf-8")
    if not texts:
        raise ValueError("No tracked source to inspect")
    docs = {p: t for p, t in texts.items() if p.endswith(DOCS)}
    sources = {p: t for p, t in texts.items() if p.endswith(CODE)}
    duplicates, skips = [], []
    environment, owners, commands = {}, {}, {}
    groups, consumers = set(), set()
    documented = set(ENV.findall("\n".join(docs.values())))
    for path, text in sources.items():
        test = (
            bool({"test", "tests", "__tests__"} & set(Path(path).parts))
            or Path(path).name.startswith("test_")
            or path.endswith("_test.py")
        )
        if not path.endswith(".py"):
            if test or path.endswith((".test.ts", ".spec.ts", ".test.js", ".spec.js")):
                other_tests(path, text, duplicates, skips)
            continue
        if not (test or path.startswith(BRIDGE) or "TLDRACK_" in text):
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(text, filename=path)
        if test:
            python_tests(path, tree, duplicates, skips)
            continue
        if path in {SETTINGS, FEATURES}:
            owners[path] = tree
        if path.startswith(BRIDGE):
            click_commands(tree, commands, groups)
        documented.update(ENV.findall(ast.get_docstring(tree) or ""))
        names = {
            s.targets[0].id: identifier(s.value)
            for s in tree.body
            if isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and identifier(node.func) == "on" and node.args and path.startswith(BRIDGE):
                consumers.add(identifier(node.args[0]))
            if (
                isinstance(node, ast.Call)
                and node.args
                and isinstance(node.func, ast.Attribute)
                and (node.func.attr == "getenv" or (node.func.attr == "get" and identifier(node.func.value) == "environ"))
            ):
                var = identifier(node.args[0])
            elif isinstance(node, ast.Subscript) and identifier(node.value) == "environ" and isinstance(node.ctx, ast.Load):
                var = identifier(node.slice)
            else:
                continue
            var = names.get(var, var)
            if ENV.fullmatch(var):
                environment.setdefault(var, f"{path}:{node.lineno}")

    today = datetime.now(timezone.utc).date()
    stale, growth = history(root, sources, today)
    corpus = "\n".join(texts.values())
    implemented = set(ENV.findall("\n".join(sources.values())))
    env_rows = [
        (place, f"{key} missing from Markdown and module docs") for key, place in environment.items() if key not in documented
    ]
    for path, text in docs.items():
        for key in sorted(set(ENV.findall(text)) - implemented):
            env_rows.append((path, f"{key} absent from tracked source"))
    return {
        "Stale TODOs": stale,
        "Large file growth": growth,
        "Orphaned assets": [(p, "No literal filename reference") for p in assets if Path(p).name not in corpus],
        "Feature switches": switches(owners[FEATURES], consumers) if FEATURES in owners else None,
        "Settings drift": settings_drift(owners[SETTINGS], docs) if SETTINGS in owners else None,
        "Environment docs": env_rows,
        "CLI docs": cli_drift(commands, groups, docs),
        "Duplicate tests": duplicates,
        "Skip and xfail markers": skips,
        "Expired exceptions": expired_exceptions(texts, today),
    }
