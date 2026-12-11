// What Node runs for `tldrack run`: import the script, take its result, write it down, exit.
//
// The script is an ES module. Its default export is the result: a function is called with the
// run's context (and awaited), any other value is awaited and kept, and a module with no default
// export returns null. The result must be JSON; `undefined` is written as null.
//
//   node runner.mjs <script.mjs> <result.json> <error.json> <scratch dir>
//
// Exactly one of the two files is written: the result as JSON text, or the error as
// {name, message, stack}. Exit 0 with a result, 1 with an error, 2 when called wrongly. The runner
// exits as soon as it has the answer, so a timer or a socket the script left open cannot hold the
// run until its deadline. Whatever the script prints goes to the CLI's logs, never to the result.
// The envelope and the limits around this: owned by bridge/tldrack/rack_script/cli.py — see the note there.

import { writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [script_path, result_path, error_path, scratch_dir] = process.argv.slice(2);

function flushed(stream) {
  return new Promise((resolve) => stream.write("", () => resolve()));
}

// Pipes are asynchronous on some systems: exiting with a write still queued would cut the log short.
async function finish(code) {
  await Promise.all([flushed(process.stdout), flushed(process.stderr)]);
  process.exit(code);
}

function error_fields(thrown) {
  if (thrown instanceof Error) {
    return { name: thrown.name, message: thrown.message, stack: thrown.stack ?? null };
  }
  return { name: "Thrown", message: String(thrown), stack: null };
}

let answered = false;

function fail(thrown) {
  if (answered) return;
  answered = true;
  try {
    writeFileSync(error_path, JSON.stringify(error_fields(thrown)));
  } catch (write_error) {
    process.stderr.write(`runner: could not write the error: ${write_error}\n`);
  }
  void finish(1);
}

// A throw from a callback the script scheduled is the script's error too, not a crash of the runner.
process.on("uncaughtException", fail);
process.on("unhandledRejection", fail);

function result_text(value) {
  let text;
  try {
    text = JSON.stringify(value === undefined ? null : value);
  } catch (thrown) {
    throw new TypeError(`the script's result is not JSON: ${thrown instanceof Error ? thrown.message : thrown}`);
  }
  if (text === undefined) {
    throw new TypeError(`the script's result is not JSON: a ${typeof value}`);
  }
  return text;
}

function context() {
  return Object.freeze({ scratch_dir });
}

async function main() {
  if (!script_path || !result_path || !error_path || !scratch_dir) {
    process.stderr.write("usage: node runner.mjs <script.mjs> <result.json> <error.json> <scratch dir>\n");
    await finish(2);
    return;
  }
  try {
    const module = await import(pathToFileURL(script_path).href);
    const exported = module.default;
    const value = typeof exported === "function" ? await exported(context()) : await exported;
    const text = result_text(value);
    if (answered) return;
    answered = true;
    writeFileSync(result_path, text);
    await finish(0);
  } catch (thrown) {
    fail(thrown);
  }
}

await main();
