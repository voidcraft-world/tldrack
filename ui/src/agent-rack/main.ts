import * as three from 'three';
console.debug(three);
// `index.html`: the rack, fed by the bridge that served the page. Owned by mount.ts.
import { mount_rack_window } from './mount.ts';

mount_rack_window('#app');
