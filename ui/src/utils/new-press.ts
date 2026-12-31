/** A press's id. A page over plain HTTP has no `randomUUID`. */
export const new_press = (): string =>
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
