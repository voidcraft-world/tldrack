// `plans.html`: every plan the rack knows, and the buttons to write, convert and lead one. The page talks
// only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The page skin, once and globally: owned by styles/native-view-board.css — see the note there.
import '../styles/native-view-board.css';
// The plan card wears the rack's own colours here too, so a plan looks the same on both pages.
import '../styles/rack-palette.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import PlansPage from './PlansPage.vue';

mount_bridge_page(PlansPage);
