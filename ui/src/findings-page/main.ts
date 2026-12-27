// `findings.html`: what the rack's agents reported and learned. The page talks only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The page skin, once and globally: owned by styles/native-view-board.css — see the note there.
import '../styles/native-view-board.css';
import '../styles/rack-palette.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import FindingsPage from './FindingsPage.vue';

mount_bridge_page(FindingsPage);
