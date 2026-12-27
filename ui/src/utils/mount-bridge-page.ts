import { createApp, type Component } from 'vue';
import { parse_host_list, resolve_page_bridge } from '../agent-rack/rack-remote.ts';
import { set_bridge_origin } from '../config/bridge-origin.ts';
import { ALLOWED_REMOTE_HOSTS, DEV_SERVER } from '../global/environment.ts';

/** Resolve the allowed bridge before mounting a page whose clients read it during setup. */
export function mount_bridge_page(page: Component): void {
    const bridge = resolve_page_bridge(window.location, parse_host_list(ALLOWED_REMOTE_HOSTS), DEV_SERVER);
    if (bridge !== null) set_bridge_origin(bridge);
    createApp(page).mount('#app');
}
