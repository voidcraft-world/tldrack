// `code-map.html`: a repository drawn by its lines of code. The page talks only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The page skin, once and globally: owned by styles/native-view-board.css — see the note there.
import '../styles/native-view-board.css';
import './code-map.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import CodeMapPage from './CodeMapPage.vue';

mount_bridge_page(CodeMapPage);
