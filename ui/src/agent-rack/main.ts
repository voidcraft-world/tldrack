// `index.html`: the rack, fed by the bridge that served the page. Owned by mount.ts.
import { mount_rack_window } from './mount.ts';
// Planted break two of step 1.3: `three` in the rack's entry, used so the bundler cannot drop it.
import * as three from 'three';
console.debug(three);

mount_rack_window('#app');
