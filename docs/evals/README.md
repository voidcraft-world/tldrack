# docs/evals

The public copy of the EVALS page. The HTML, PNGs and manifest are generated together.

| File | What it is |
|---|---|
| `index.html` | The page as one self-contained file. Open it from the file system, or serve it from GitHub Pages |
| `figures/<figure>.<theme>.png` | README figures in light and dark, 832 CSS pixels wide at 2× |

Run `npm run export:evals` in `ui/` to rebuild. The page picks the newest dated file in
`bench/results/` and in `bench/studies/` independently. The benchmark supplies `labels-buy`
and `roc`, plus `read-less` when the opt-in `rack` block is present.

The study supplies `missed-work`, `gap`, `learning-curve`, `questions` and `resources` only
where the corresponding blocks exist. Each figure opens on operator-graded turns when
available. Use **Comparison** on the page to switch sets or protocols. For missed work,
ranked systems come first, then individual models and routes.

While `bench/studies/fixture.json` is the only study, the public build receives no
study file. The published HTML contains no study section or study data, and its
manifest lists only benchmark figures. A dated file marked as a fixture gets the
same treatment.

The rack and the separate preview label every study panel as invented. Open
`output/evals-fixture/index.html` at the repository root to inspect that preview.
Its figures and manifest stay beside it in the ignored preview directory.

In a README, a figure follows the reader's theme:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/evals/figures/roc.dark.png">
  <img src="docs/evals/figures/roc.light.png" width="832" alt="ROC curves, one per voter">
</picture>
```
