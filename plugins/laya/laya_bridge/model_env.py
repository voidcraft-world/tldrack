"""The environment every process that loads a Laya model runs with: laya-serve (`runtime.py`) and laya-lab (`cli.main`).

HUB KERNELS ARE OFF. Since 5.25.0 transformers installs `kernels` and turns it on by default: a `from_pretrained` load
may download compiled code from the Hugging Face Hub and run it in place of the model's own layers. Laya's weights are
pinned to a reviewed revision, and that code would be neither pinned nor reviewed here. laya builds its encoder with
`from_config`, which leaves kernels off today; this holds if a later laya release loads it the other way.

transformers reads the variable at each load (`_kernels_enabled`), and only 1, true, y, yes and on (any case) enable it.
`NO` outranks a caller's `use_kernels=True`. It does not cover an `attn_implementation` that names a Hub repository;
laya asks for `sdpa`. Both users lay `MODEL_ENV` OVER what they inherited, so a value the operator's shell exports
cannot turn kernels back on. To allow them, change it here.
Stdlib only: owned by plugins/laya/README.md — see "Pure modules".
"""

from __future__ import annotations

HUB_KERNELS_ENV = "USE_HUB_KERNELS"
MODEL_ENV = {HUB_KERNELS_ENV: "NO"}
