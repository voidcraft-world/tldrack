// `review.html`: Laya review. The page talks only to the bridge, whose guards are the gate.
// Import order: owned by storage/migrate-keys.ts — see the note there.
import '../storage/migrate-keys.ts';
import '../styles/boot.ts';
// The page skin and the page's shared pieces, once and globally: each stylesheet's header owns why.
import '../styles/native-view-board.css';
import './laya-review.css';

import { mount_bridge_page } from '../utils/mount-bridge-page.ts';
import LayaReviewDeck from './LayaReviewDeck.vue';

mount_bridge_page(LayaReviewDeck);
