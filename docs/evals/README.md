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

The [blind study](../../bench/studies/2026-12-29.json) supplies two figures.
**Missed work** shows seven systems at their frozen thresholds on one operator’s
blind grades. **Invented against real** compares Kev-4B on the same question
across two sets. [Methods and results](../../lab/README.md#what-the-decision-studies-found)
explain why the two Kev-4B entries answer different questions.

When the newest study is a fixture, the public build omits the study section
and its figures. Only then does the export also write a separate preview to
`output/evals-fixture/index.html`, with each study panel marked as invented.

In a README, a figure follows the reader's theme:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/evals/figures/roc.dark.png">
  <img src="docs/evals/figures/roc.light.png" width="832" alt="ROC curves, one per voter">
</picture>
```
