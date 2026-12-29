"""What kind of work a process is. Every command line is invented."""

import pytest

from devices_plugin.causes import (
    AGENTS,
    APPS,
    BROWSERS,
    BUILDS,
    CAUSES,
    FILES,
    OTHER,
    TESTS,
    TLDRACK,
    cause_of,
    own_cause,
)

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CHROME_HELPER = (
    "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/Versions/1.2.3/Helpers/"
    "Google Chrome Helper (Renderer).app/Contents/MacOS/Google Chrome Helper (Renderer) --type=renderer"
)


def cause(command, parent=None, patterns=None):
    return cause_of(command, own_cause(command, patterns), parent)


@pytest.mark.parametrize(
    "command",
    [
        "/venv/bin/python -m pytest -q tests",
        "/opt/x/Python.app/Contents/MacOS/Python /venv/bin/pytest",
        "python3.12 -X dev -m unittest discover",
        "uv run --project plugins/one pytest -q",
        "uvx --from pytest==9.2.0 pytest -q tests",
        "coverage run -m pytest",
        "node /repo/node_modules/.bin/vitest run",
        "node (vitest 3)",
        "node /repo/node_modules/jest/bin/jest.js",
        "node /repo/node_modules/mocha/lib/cli/cli.js",
        "node --test tests/unit",
        "/opt/bin/node --enable-source-maps --test-timeout=0 tests/unit/a.test.ts",
        "node /repo/node_modules/@playwright/test/cli.js test --shard 1/2",
        "npx playwright test",
        "npm test",
        "npm run test:unit",
        "node /opt/lib/node_modules/npm/bin/npm-cli.js run test",
        "pnpm -r run test",
        "cargo test --workspace",
        "cargo nextest run",
        "go test ./...",
        "/tmp/go-build1/b001/parser.test -test.v",
        "./gradlew :app:testDebugUnitTest",
        "java -Xmx512m worker.GradleWorkerMain 'Gradle Test Executor 1'",
        "make test",
        "bun test",
    ],
)
def test_a_test_runner_is_tests_however_it_is_started(command):
    assert cause(command, AGENTS) == TESTS


@pytest.mark.parametrize(
    "command",
    [
        "node /repo/node_modules/typescript/lib/tsserver.js --useInferredProjectPerProjectRoot",
        "/repo/node_modules/@typescript/native/lib/tsc --noEmit",
        "node /repo/node_modules/.bin/vite --host",
        "/repo/node_modules/esbuild/bin/esbuild --service=0.25",
        "npm run build",
        "npm run typecheck",
        "uvx ruff@0.17.7 check tests",
        "python -m mypy src",
        "/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/clang -c a.c",
        "rustc --crate-name demo",
        "cargo build",
        "make all",
        "java -cp /home/me/.gradle/wrapper org.gradle.launcher.daemon.bootstrap.GradleDaemon",
    ],
)
def test_checks_compilers_and_bundlers_are_builds(command):
    assert cause(command, AGENTS) == BUILDS


@pytest.mark.parametrize(
    "command, expected",
    [
        ("/System/Library/Frameworks/CoreServices.framework/Support/mds_stores", FILES),
        ("/usr/libexec/spotlightknowledged.updater", FILES),
        ("watchman --foreground", FILES),
        ("git fsmonitor--daemon run", FILES),
        ("claude --model opus fix the build, then run pytest", AGENTS),
        ("node /opt/lib/node_modules/@openai/codex/bin/codex.js", AGENTS),
        ("codex app-server daemon", AGENTS),
        ("npm exec some-mcp-server", AGENTS),
        ("/venv/bin/python /venv/bin/tldrack lead wait", TLDRACK),
        ("ttyd -p 7681 tmux", TLDRACK),
        ("tmux new-session -d -s agent-1 claude", TLDRACK),
        ("/Applications/Claude.app/Contents/MacOS/Claude", APPS),
        ("/Users/me/Applications/My Editor.app/Contents/MacOS/Editor --flag", APPS),
        ("/snap/player/12/bin/player", APPS),
        (
            "/System/Library/Frameworks/WebKit.framework/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent",
            APPS,
        ),
    ],
)
def test_the_rest_of_the_causes(command, expected):
    assert cause(command) == expected


# ── two kinds of browser ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command", [CHROME, CHROME_HELPER, "/opt/google/chrome/chrome --type=gpu-process", "/usr/lib/firefox/firefox"]
)
@pytest.mark.parametrize("parent", [None, APPS])
def test_the_browser_i_opened_is_an_app(command, parent):
    assert cause(command, parent) == APPS


@pytest.mark.parametrize(
    "command",
    [
        f"{CHROME} --user-data-dir=/private/tmp/profile-1",
        f"{CHROME} --user-data-dir=/var/folders/ab/cd/T/agent-profile",
        f"{CHROME} --user-data-dir=/Users/me/.cache/chrome-devtools-mcp/chrome-profile",
        f"{CHROME} --headless=new --dump-dom",
        f"{CHROME} --remote-debugging-pipe",
        "/Users/me/Library/Caches/ms-playwright/chromium-1/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        "/home/me/.cache/ms-playwright/chromium_headless_shell-1/chrome-linux/headless_shell --type=renderer",
        "/home/me/.cache/ms-playwright/webkit-1/minibrowser-wpe/bin/WPEWebProcess 7",
        "/usr/lib/firefox/firefox -headless -profile /tmp/rust_mozprofile",
        "/x/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    ],
)
def test_an_automated_browser_is_an_agents_even_when_nothing_above_it_is_left(command):
    assert cause(command, None) == BROWSERS
    assert cause(command, TESTS) == BROWSERS


@pytest.mark.parametrize("parent", [AGENTS, TESTS, BUILDS, BROWSERS])
def test_a_plain_browser_a_tool_started_is_an_agents(parent):
    assert cause(CHROME, parent) == BROWSERS


def test_what_drives_a_browser_is_counted_with_it():
    for command in (
        "node /repo/node_modules/@playwright/mcp/cli.js",
        "npx @playwright/mcp@latest",
        "/site-packages/playwright/driver/node /site-packages/playwright/driver/package/cli.js run-driver",
        "chromedriver --port=9515",
    ):
        assert cause(command, AGENTS) == BROWSERS, command


# ── parents ────────────────────────────────────────────────────────────────────────────────────


def test_a_process_that_says_nothing_is_counted_with_its_parent():
    assert cause("git status", AGENTS) == AGENTS
    assert cause("python -c 'import sys'", TESTS) == TESTS
    assert cause("git status", None) is None


def test_the_compiler_a_test_run_starts_is_tests():
    assert cause("node /repo/node_modules/esbuild/bin/esbuild", TESTS) == TESTS
    assert cause("claude --version", TESTS) == TESTS


def test_a_shell_in_a_terminal_app_starts_afresh():
    assert cause("-zsh", APPS) is None
    assert cause("/bin/bash", AGENTS) == AGENTS


def test_a_word_in_a_prompt_or_a_path_decides_nothing():
    for command in ("vim tests/pytest.ini", "less /repo/node_modules/vitest/README.md", "cat jest.config.js", "zsh -c pytest"):
        assert cause(command) is None, command


def test_the_operators_patterns_come_first_and_ignore_the_parents():
    patterns = {FILES: ("my-indexer",), OTHER: ("quiet-tool",)}
    assert cause("python /x/my-indexer.py", TESTS, patterns) == FILES
    assert cause("claude quiet-tool", None, patterns) == OTHER
    assert cause("claude", None, patterns) == AGENTS


def test_an_empty_or_odd_command_is_nothing_never_an_error():
    for command in ("", " ", "(", "''", "/", "-", "node", "python -m", "uv", "npx --", "@", "[kworker/0:1]"):
        assert cause(command) in (None, *CAUSES)
