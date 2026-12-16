// `settings.html`: the rack's settings, as a page of its own. It talks to one bridge, whose guards
// are the gate: the one that served it, or the one this device's rack is pointed at
// (`rack-remote.ts` `page_bridge_origin`).
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The review page's skin, then this page's own pieces on top of it: settings.css owns why.
import '../styles/native-view-board.css';
import '../laya-review/laya-review.css';
import './settings.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import SettingsPage from './SettingsPage.vue';

mount_bridge_page(SettingsPage);
