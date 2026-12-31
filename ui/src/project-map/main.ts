// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
import '../styles/rack-palette.css';
import './map.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import ProjectMapPage from './ProjectMapPage.vue';

mount_bridge_page(ProjectMapPage);
