// What Node runs for `tldrack run`: load the script, take its result, write it down, exit.
//
// The script is one of two things, told apart by parsing, never by guessing:
//
//   a BODY     what an async function would hold: `return` its result. `rack`, `args` and `scratch_dir`
//              are its parameters. Static `import` is not a body's; `await import()` is. It is wrapped
//              into `body.mjs` beside the script, on the same line, so a stack's line numbers are the
//              script's own.
//   a MODULE   anything that does not parse as a body (it has `import` or `export`). Its default export
//              is the result: a function is called with `{ rack, args, scratch_dir }` and awaited, any
//              other value is awaited and kept, and a module with no default export returns null.
//
// `rack`, `args` and `scratch_dir` are globals too, for a module's top level. The rack API: rack.mjs, its
// types rack.d.ts. Its context (the bridge's port, the pane, the run's deadline, the script's words)
// arrives in TLDRACK_RACK_CONTEXT from cli.py and is taken out of the environment before the script
// loads, so nothing the script starts inherits it. The result must be JSON; `undefined` is written as null.
//
//   node runner.mjs <script.mjs> <result.json> <error.json> <scratch dir>
//
// Exactly one of the two files is written: the result as JSON text, or the error as
// {name, message, stack}. Exit 0 with a result, 1 with an error, 2 when called wrongly. The runner
// exits as soon as it has the answer, so a timer or a socket the script left open cannot hold the
// run until its deadline. Whatever the script prints goes to the CLI's logs, never to the result.
// The envelope and the limits around this: owned by bridge/tldrack/rack_script/cli.py — see the note there.
//
// THE RUN TRACE. Every rack call the script makes is recorded as it happens and posted to the bridge (names,
// sizes, times, never a value). Each way out of here closes it first, naming the call the run died inside;
// the cap on that wait and what a SIGTERM does: owned by trace.mjs — see the note there.

import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

import { create_rack } from "./rack.mjs";
import { NO_TRACE, create_trace } from "./trace.mjs";

export const CONTEXT_ENV = "TLDRACK_RACK_CONTEXT";

const [script_path, result_path, error_path, scratch_dir] = process.argv.slice(2);

function flushed(stream) {
  return new Promise((resolve) => stream.write("", () => resolve()));
}

/** The run trace (file header); inert until `scope` has the context. */
let trace = NO_TRACE;

// Pipes are asynchronous on some systems: exiting with a write still queued would cut the log short.
async function finish(code, died_in = null) {
  await trace.close({ died_in });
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
  void finish(1, trace.died_in(thrown));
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

/** The context cli.py handed over, read once and taken out of the environment (file header). */
function take_context() {
  const raw = process.env[CONTEXT_ENV];
  delete process.env[CONTEXT_ENV];
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function scope() {
  const given = take_context();
  const args = Object.freeze(Array.isArray(given?.args) ? given.args.map(String) : []);
  if (given) trace = create_trace(given);
  const rack = given ? create_rack({ ...given, scratch_dir }, trace) : null;
  return Object.freeze({ rack, args, scratch_dir });
}

/** The script as a body: `{run}`, or `{error}` (the SyntaxError) when it does not parse as a function body. */
async function as_body(text) {
  const wrapper = join(dirname(script_path), "body.mjs");
  writeFileSync(wrapper, `export default async function (rack, args, scratch_dir) {${text}\n}\n`);
  try {
    return { run: (await import(pathToFileURL(wrapper).href)).default };
  } catch (thrown) {
    if (thrown instanceof SyntaxError) return { error: thrown };
    throw thrown;
  }
}

async function load(given) {
  const body = await as_body(readFileSync(script_path, "utf8"));
  if (body.run) return body.run(given.rack, given.args, given.scratch_dir);
  let module;
  try {
    module = await import(pathToFileURL(script_path).href);
  } catch (thrown) {
    if (thrown instanceof SyntaxError) {
      throw new SyntaxError(`not a body (${body.error.message}) and not a module (${thrown.message})`);
    }
    throw thrown;
  }
  const exported = module.default;
  return typeof exported === "function" ? exported(given) : exported;
}

async function main() {
  if (!script_path || !result_path || !error_path || !scratch_dir) {
    process.stderr.write("usage: node runner.mjs <script.mjs> <result.json> <error.json> <scratch dir>\n");
    await finish(2);
    return;
  }
  try {
    const given = scope();
    Object.assign(globalThis, { rack: given.rack, args: given.args, scratch_dir: given.scratch_dir });
    const value = await load(given);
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
