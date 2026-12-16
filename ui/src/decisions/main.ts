// `decisions.html`: every decision a lead has waiting on the operator, whole and at reading size. The page
// talks only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The page skin, once and globally: owned by styles/native-view-board.css — see the note there.
import '../styles/native-view-board.css';
// The DECISIONS card wears the rack's own colours here too, so a decision looks the same on both pages.
import '../styles/rack-palette.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import DecisionsPage from './DecisionsPage.vue';

mount_bridge_page(DecisionsPage);
