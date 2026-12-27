// `index.html`: the rack, fed by the bridge that served the page. Owned by mount.ts, which is imported
// first: `storage/migrate-keys.ts` owns why.
import { mount_rack_window } from './mount.ts';
import { REPORT_HASH, findings_address } from './findings-window.ts';

// A link from before the findings page asks the rack for a report. That page has them now.
if (window.location.hash.startsWith(REPORT_HASH)) window.location.replace(findings_address(window.location.hash));
else mount_rack_window('#app');
