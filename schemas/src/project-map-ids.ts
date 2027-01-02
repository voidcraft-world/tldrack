/** The launcher reads only these patterns. Keep it independent of the full wire and its validators. */
/** An opaque id, bound to one repository when it is enrolled. */
export const MAP_PROJECT_ID_RE = /^prj-[0-9a-f]{12}$/;
/** A record's id says its kind. */
export const MAP_RECORD_ID_RE = /^(?:result|decision|idea)-[0-9a-f]{12}$/;
export const MAP_FEATURE_ID_RE = /^feature-[0-9a-f]{12}$/;
