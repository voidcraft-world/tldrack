"""What KIND of work a process is: tests, an agent's browser, a build. Pure: a command and its parent's cause in, a cause out.

── OWN COMMAND FIRST, THEN THE PARENTS ─────────────────────────────────────────
A process says what it is by the PROGRAM it runs, never by a word somewhere in its command line:
an agent's prompt that mentions pytest is not a test run. An interpreter or a runner (`python -m`,
`node`, `npx`, `uv run`) is looked through to the program it starts. A process that says nothing
(a shell, `git`, a script) is counted with whatever started it. Three rules are not that plain:

- TESTS WIN DOWNWARDS. The compiler a test run starts is there because of the tests, so everything
  under a test runner is `tests`, except a browser.
- A BROWSER IS TWO CAUSES. One with automation flags, a downloaded test build or a throwaway profile
  is an agent's, wherever it hangs. So is one that a tool started (an agent, a test, a build). Any
  other is the one the operator opened: `apps`.
- A TERMINAL IS NOT WHAT RUNS IN IT. A shell under an app starts afresh, and so does a tmux pane;
  otherwise every command typed in a terminal would be "your apps".

What nothing here can name is `other`, and is shown.

── PATTERNS ARE FOR ANY DEVELOPER ──────────────────────────────────────────────
Nothing about one operator's machine belongs in this file. Theirs go in the `causes` setting (README
§ Settings), whose substrings are tried before anything here.

The command line is read for that decision and never leaves the plugin: it can carry a token.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import NamedTuple

from devices_plugin.sessions import AGENT_BINARIES, MCP_RE

TESTS, BROWSERS, BUILDS, FILES, AGENTS, TLDRACK, APPS, OTHER = CAUSES = (
    "tests",
    "browsers",
    "builds",
    "files",
    "agents",
    "tldrack",
    "apps",
    "other",
)

Patterns = Mapping[str, tuple[str, ...]]


class Own(NamedTuple):
    """What a command says about itself. `final`: its parents have no say."""

    cause: str | None = None
    final: bool = False
    #: A browser nothing marks as automated: whose it is depends on what started it.
    browser: bool = False
    #: A shell, or tmux: `module header`, "a terminal is not what runs in it".
    shell: bool = False
    tmux: bool = False


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_TESTS = _words(
    "pytest py.test unittest nose2 tox nox vitest jest mocha ava karma jasmine cypress testcafe wdio web-test-runner wtr "
    "ctest rspec minitest phpunit pest nextest cargo-nextest gotestsum xctest behave robot"
)
_BUILDS = _words(
    # checks
    "tsc vue-tsc tsgo tsserver mypy dmypy pyright pyright-langserver basedpyright ruff black flake8 pylint oxlint eslint "
    "eslint_d biome prettier stylelint golangci-lint shellcheck clang-tidy clang-format rust-analyzer gopls clangd "
    "typescript-language-server vue-language-server "
    # compilers and linkers
    "cc c++ gcc g++ clang clang++ cc1 cc1plus collect2 ld ld64 lld ld.lld mold rustc clippy-driver swiftc swift-frontend "
    "javac kotlinc zig ghc nasm "
    # build tools and bundlers
    "make gmake cmake ninja meson bazel bazelisk buck2 cargo go swift swift-build xcodebuild SWBBuildService XCBBuildService "
    "gradle gradlew mvn mvnw sbt dotnet msbuild vite esbuild rollup rolldown webpack rspack parcel turbo nx swc tsup tsdown "
    "next nuxt buildkitd"
)
_FILES = _words(
    "mds mds_stores mdworker mdworker_shared mdbulkimport mdsync corespotlightd managedcorespotlightd spotlightknowledged "
    "fseventsd watchman fswatch inotifywait inotifywatch watchexec entr nodemon chokidar chokidar-cli "
    "tracker-miner-fs tracker-miner-fs-3 tracker-extract-3 localsearch-3 baloo_file baloo_file_extractor updatedb"
)
_AGENTS = AGENT_BINARIES | _words(
    "claude-code codex-cli gemini gemini-cli aider opencode cursor-agent copilot qwen qwen-code openhands"
)
_TLDRACK = frozenset(("tldrack", "ttyd"))
_SHELLS = _words("sh bash zsh fish dash ksh tcsh nu pwsh login")
#: Drives a browser for somebody else: it and the browser under it are one cause.
_DRIVER_RE = re.compile(
    r"^(playwright.*|@playwright/.*|puppeteer.*|chromedriver|geckodriver|msedgedriver|selenium.*|chrome-devtools-mcp|agent-browser)$"
)

#: Runs the program one of its words names. Its own options may take values, so every word is tried.
_RUNNERS = _words(
    "npx npm pnpm pnpx yarn bun bunx deno corepack uv uvx pipx poetry hatch pdm rye coverage bundle "
    "env nohup nice time timeout caffeinate stdbuf setsid sudo xargs mise asdf direnv dotenv"
)
#: Tools whose next words say whether they build or test.
_VERBED = _words("npm pnpm yarn bun deno make gmake cargo go swift dotnet gradle gradlew mvn mvnw bazel bazelisk nx turbo")
_TEST_VERB_RE = re.compile(r"^(:[\w-]+)*:?(tests?|nextest|unittest|e2e)([:_A-Z-]|$)")
_BUILD_VERB_RE = re.compile(r"^(build|compile|bundle|lint|typecheck|type-check|check|tsc)([:_-]|$)")
#: Interpreter options whose value is the next word.
_VALUE_OPTIONS = frozenset(("-W", "-X", "-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions"))
_WORDS_READ = 24
_RUNNER_WORDS = 8

_JAVA_TESTS_RE = re.compile(r"Gradle Test Executor|org\.junit|surefire|org\.testng")
_JAVA_BUILDS_RE = re.compile(
    r"org\.gradle|kotlin-compiler|KotlinCompileDaemon|org\.codehaus\.plexus|org\.apache\.maven|sbt-launch|bazel"
)

# An executable's own path, which may hold spaces ("Google Chrome.app"): up to the first option or second path.
_PATH = r"^/(?:(?! [-/]).)*?"
_BROWSER_APP_RE = re.compile(
    _PATH
    + r"/(Google Chrome( for Testing| Canary| Beta| Dev)?|Chromium|Microsoft Edge( Canary| Beta| Dev)?|Brave Browser|Firefox"
    r"( Developer Edition)?|Firefox Nightly|Nightly|Camoufox|Safari|Arc|Vivaldi|Opera|Orion|Zen)\.app/Contents/"
)
_BROWSERS = _words(
    "chrome google-chrome google-chrome-stable chromium chromium-browser chrome-headless-shell headless_shell msedge "
    "microsoft-edge brave brave-browser firefox firefox-bin firefox-esr camoufox MiniBrowser vivaldi-bin opera"
)
_AUTOMATED_RE = re.compile(
    r"/ms-playwright/|/Google Chrome for Testing\.app/|chrome-headless-shell|headless_shell|camoufox|/puppeteer/"
    r"|\s--?headless\b|\s--enable-automation\b|\s--remote-debugging-pipe\b|\s-juggler|\s--marionette\b",
    re.IGNORECASE,
)
#: A profile in a temporary or cache directory, or one an automation tool named.
_THROWAWAY_RE = re.compile(
    r"\s(--user-data-dir[= ]|--?profile )\"?(/private)?"
    r"(/tmp/|/var/tmp/|/var/folders/|/dev/shm/|\S*/\.?(cache|tmp|temp|scratchpad)/|\S*(playwright|puppeteer|selenium|devtools-mcp|mcp-chrome))",
    re.IGNORECASE,
)
# A bundle outside the system's own directories, or a helper that names itself from inside one. Homebrew's Python is a
# bundle too, and is an interpreter rather than an app.
_APP_RE = re.compile(r"^(?!/System/Library/|/Library/Developer/)(?!.*/Python\.app/)(" + _PATH[1:] + r"\.app/Contents/|Contents/)")
#: Safari's pages, and any app's web view: started by launchd, so nothing above them says so.
_WEBVIEW_RE = re.compile(r"^/System/\S*/com\.apple\.WebKit\.")
_SNAP_RE = re.compile(r"^/snap/")
_LINUX_APPS = _words(
    "code cursor zed zed-editor idea sublime_text slack discord spotify thunderbird obsidian soffice.bin gnome-terminal-server "
    "konsole kitty alacritty wezterm-gui ghostty"
)
_PACKAGE_RE = re.compile(r"/node_modules/(?!\.bin/)((?:@[^/]+/)?[^/]+)")
_DRIVER_PATH_RE = re.compile(r"/(playwright|puppeteer)/")
_SCRIPT_SUFFIX_RE = re.compile(r"\.(js|cjs|mjs|ts|py|exe)$")
_VERSION_RE = re.compile(r"(?<=.)[=@<>~!\[].*$")


def _names(word: str) -> set[str]:
    """What a word could be calling: its file name, and the npm package a script lives in."""
    base = os.path.basename(word.strip("\"'()").rstrip(":/"))
    base = _SCRIPT_SUFFIX_RE.sub("", _VERSION_RE.sub("", base.lstrip("-")))
    if re.fullmatch(r"[Pp]ython[\d.]*t?", base):
        base = "python"
    names = {base}
    packages = _PACKAGE_RE.findall(word)
    if word.startswith("@"):
        names.add(word[:1] + _VERSION_RE.sub("", word[1:]))
    if packages:
        names |= {packages[-1], packages[-1].rpartition("/")[2]}
    if _DRIVER_PATH_RE.search(word):
        names.add("playwright")
    return names


def _program(words: list[str], depth: int = 0) -> str | None:
    """The cause of the program `words` runs, looking through interpreters and runners."""
    if not words or depth > 3:
        return None
    names = _names(words[0])
    rest = words[1:]
    plain = [word for word in rest if not word.startswith(("-", "+"))][:_RUNNER_WORDS]
    # A process that titles itself, "node (vitest 2)", names the tool where its script would be.
    if any(_DRIVER_RE.match(name) for name in names):
        return TESTS if "test" in plain[:1] else BROWSERS
    if names & _TESTS or words[0].endswith(".test"):
        return TESTS
    if names & _VERBED:
        if any(_TEST_VERB_RE.match(word) for word in plain):
            return TESTS
        if names & _RUNNERS and any(_BUILD_VERB_RE.match(word) for word in plain[:2]):
            return BUILDS
    if names & _BUILDS:
        return BUILDS
    if (
        names & _FILES
        or any(name.startswith("spotlightknowledged.") for name in names)
        or ("git" in names and "fsmonitor--daemon" in plain[:1])
    ):
        return FILES
    if names & _AGENTS or any(name.startswith("codex-") for name in names) or "/claude/versions/" in words[0]:
        return AGENTS
    if "mcp" in names or MCP_RE.search(words[0]):
        return AGENTS
    if names & _TLDRACK:
        return TLDRACK
    if names & {"python", "node", "nodejs"}:
        return _script(rest, depth)
    if names & _RUNNERS:
        found = {_program([word, *rest[rest.index(word) + 1 :]], depth + 1) for word in plain} - {None}
        return next((cause for cause in CAUSES if cause in found), None)
    return None


def _script(rest: list[str], depth: int) -> str | None:
    """An interpreter's program: its `-m` module or its first word that is not an option."""
    index = 0
    while index < len(rest):
        word = rest[index]
        if word == "-m":
            return _program(rest[index + 1 :], depth + 1)
        if word == "--test" or word.startswith("--test-"):
            return TESTS
        if word in ("-c", "-e", "-p", "--eval", "--print"):
            return None
        if not word.startswith("-"):
            return _program(rest[index:], depth + 1)
        index += 2 if word in _VALUE_OPTIONS else 1
    return None


def own_cause(command: str, patterns: Patterns | None = None) -> Own:
    """What `command` says about itself, before its parents are asked."""
    for cause, markers in (patterns or {}).items():
        if any(marker in command for marker in markers):
            return Own(cause, final=True)
    words = command.split(None, _WORDS_READ)
    if not words:
        return Own()
    first = _names(words[0])
    if _BROWSER_APP_RE.match(command) or first & _BROWSERS:
        if _AUTOMATED_RE.search(command) or _THROWAWAY_RE.search(command):
            return Own(BROWSERS, final=True)
        return Own(browser=True)
    if "/ms-playwright/" in words[0]:
        return Own(BROWSERS, final=True)
    if "tmux" in first:
        return Own(TLDRACK, tmux=True)
    if first & _SHELLS:
        return Own(shell=True)
    if "java" in first:
        return Own(TESTS if _JAVA_TESTS_RE.search(command) else BUILDS if _JAVA_BUILDS_RE.search(command) else None)
    return Own(_program(words))


def is_app(command: str) -> bool:
    """A program the operator opened, by where it lives. Asked last: an agent can start one too."""
    if _APP_RE.match(command) or _WEBVIEW_RE.match(command) or _SNAP_RE.match(command):
        return True
    words = command.split(None, 1)
    return bool(words) and os.path.basename(words[0]) in _LINUX_APPS


def cause_of(command: str, own: Own, parent: str | None) -> str | None:
    """The cause, given the parent's; None when nothing names it (drawn as `other`)."""
    if own.final:
        return own.cause
    if own.browser:
        return APPS if parent in (None, APPS, OTHER) else BROWSERS
    if parent == TESTS:
        return BROWSERS if own.cause == BROWSERS else TESTS
    if own.cause is not None:
        return own.cause
    if parent == APPS and own.shell:
        return None
    if parent is not None:
        return parent
    return APPS if is_app(command) else None
