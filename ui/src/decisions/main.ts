// `decisions.html`: every decision a lead has waiting on the operator, whole and at reading size. The page
// talks only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '@fontsource/roboto/latin-400.css';
import '../styles/boot.ts';
// The page skin, once and globally: owned by styles/native-view-board.css — see the note there.
import '../styles/native-view-board.css';
// The DECISIONS card wears the rack's own colours here too, so a decision looks the same on both pages.
import '../styles/rack-palette.css';

import { createApp } from 'vue';
import DecisionsPage from './DecisionsPage.vue';
import { parse_host_list, resolve_page_bridge } from '../agent-rack/rack-remote.ts';
import { set_bridge_origin } from '../config/bridge-origin.ts';
import { ALLOWED_REMOTE_HOSTS } from '../global/environment.ts';

// Before mount: every client reads it (`config/bridge-origin.ts`).
const bridge = resolve_page_bridge(window.location, parse_host_list(ALLOWED_REMOTE_HOSTS));
if (bridge !== null) set_bridge_origin(bridge);

createApp(DecisionsPage).mount('#app');
