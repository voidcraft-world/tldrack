/**
 * Rented machines in the rack's DEVICES section. Two wires, both owned here:
 *
 * - `CloudListSchema`: the one JSON object the operator's own `list` command prints (`plugins.devices.cloud` in
 *   settings.json). A tool that wants to be drawn holds its output to it.
 * - `CloudStatusSchema`: what the devices plugin's `GET /plugin/devices/state` and `/vitals` carry as `cloud`, that
 *   object read as untrusted JSON and rebuilt, with its age, why the newest read failed, and the newest press.
 *
 * The rack knows no cloud and holds no credential: which provider, what a start costs and whether one is allowed are
 * the command's answers. The Python twin, and when each command runs: `plugins/devices/devices_plugin/cloud_view.py`.
 */
import { z } from 'zod';

/**
 * `reclaiming`: the provider said it takes the machine back, at `reclaim_at`. `failed`: it needs a look, and may still
 * cost money. A state this version does not know reads as `failed`.
 */
export const CLOUD_STATES = ['off', 'launching', 'live', 'reclaiming', 'stopping', 'failed'] as const;
export type CloudState = (typeof CLOUD_STATES)[number];
export const CLOUD_VERBS = ['start', 'stop'] as const;
export type CloudVerb = (typeof CLOUD_VERBS)[number];
/**
 * `POST` with no argument, and with the operator's decision secret (`decision-secret.ts`): a start spends their money.
 * 202: the command runs. 409: one runs already. 403: not the operator. 404: not configured, or switched off.
 */
export const CLOUD_ROUTES: Readonly<Record<CloudVerb, string>> = {
  start: '/plugin/devices/cloud/start',
  stop: '/plugin/devices/cloud/stop',
};

export const CLOUD_MACHINES_MAX = 16;
export const CLOUD_LABEL_MAX = 120;
export const CLOUD_ERROR_MAX = 240;
/** A machine's name and its ssh alias: the bridge core's rule for a compute host, which also keeps `local` for this machine. */
export const CLOUD_NAME_RE = /^(?!local$)[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/i;

const label = z.string().min(1).max(CLOUD_LABEL_MAX).nullable();
const usd = z.number().finite().nonnegative().nullable();
/** ISO 8601 with its zone, or null: not known, or not so. The plugin serves it as UTC (`…Z`). */
const at = z.iso.datetime({ offset: true }).nullable();

export const CloudMachineSchema = z.object({
  /** What the rack calls it. The row of `devices` with this name and `cloud: true` holds its samples. */
  name: z.string().regex(CLOUD_NAME_RE),
  provider: label,
  state: z.enum(CLOUD_STATES).catch('failed'),
  type: label,
  region: label,
  /** The alias of the operator's ssh configuration that reaches it. Without one it is drawn and never sampled. */
  ssh: z.string().regex(CLOUD_NAME_RE).nullable(),
  started_at: at,
  /** When it ends by itself. */
  ends_at: at,
  reclaim_at: at,
  usd_per_h: usd,
  /** What this machine has cost since `started_at`. */
  usd_spent: usd,
});
export type CloudMachine = z.infer<typeof CloudMachineSchema>;

const readout = {
  /** Two may share a name when a tool lost count of what it started, so a page does not key on it. */
  machines: z.array(CloudMachineSchema).max(CLOUD_MACHINES_MAX),
  /** The most the operator lets it spend, and what is spent so far, every machine included. */
  usd_limit: usd,
  usd_total: usd,
  can_start: z.boolean(),
  /** Why not, in the tool's words. */
  why_not: z.string().min(1).max(CLOUD_ERROR_MAX).nullable(),
};

/** What `list` prints. */
export const CloudListSchema = z.object(readout);
export type CloudList = z.infer<typeof CloudListSchema>;

/** The newest press since the bridge started. */
export const CloudActionSchema = z.object({
  verb: z.enum(CLOUD_VERBS),
  state: z.enum(['running', 'done', 'failed']),
  /** Seconds since it began while it runs, since it ended after. */
  age_s: z.number().finite().nonnegative(),
  /** The command's last stderr line when it failed. */
  error: z.string().max(CLOUD_ERROR_MAX).nullable(),
});
export type CloudAction = z.infer<typeof CloudActionSchema>;

export const CloudStatusSchema = z.object({
  ...readout,
  /** Seconds since `list` last answered; null before the first answer, when there are no machines to show yet. */
  age_s: z.number().finite().nonnegative().nullable(),
  /** Why the newest read failed. The rest is then the last good one, except `can_start`, which is false. */
  error: z.string().max(CLOUD_ERROR_MAX).nullable(),
  action: CloudActionSchema.nullable(),
});
export type CloudStatus = z.infer<typeof CloudStatusSchema>;
