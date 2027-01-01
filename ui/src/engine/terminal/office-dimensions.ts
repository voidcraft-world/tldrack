// Shared camera measurements stay independent of the rack session layout.
export const FACE_HEIGHT = 1.68;

/** Office geometry, in office units. One owner: the scene reads these too. */
export const OFFICE_GEOMETRY = {
    /** Desk top. */
    desk_width: 1.6,
    desk_depth: 0.8,
    desk_height: 0.75,
    /** Centre-to-centre along a pod's row. */
    desk_pitch_x: 2.0,
    /** Desk centre's distance from the pod spine: a 0.4-unit gap separates facing tops. */
    desk_offset_z: 0.6,
    /** Where the agent sits, measured from the desk centre, away from the spine. */
    seat_offset_z: 0.8,
    /** Two facing rows of this many desks make one pod. */
    pod_columns: 4,
    /** Spine-to-spine distance between stacked pods. */
    pod_pitch_z: 4.8,
    /** Clear floor between a room's wall and its outermost desk/seat. */
    room_padding: 1.0,
    /** Extra depth along the room's front (+z) edge for its name. */
    label_strip: 1.2,
    /** Floor between two bands of a room; the divider runs down its middle. */
    band_gap: 0.9,
    /** Floor between neighbouring rooms. */
    room_gap: 1.4,
    /** Narrower aisle joining services to the agent rooms. */
    service_gap: 0.6,
    server_width: 0.9,
    server_height: 1.8,
    server_depth: 0.85,
    server_pitch_x: 1.6,
    server_pitch_z: 2.2,
} as const;
