# Assets and licenses

Every external asset used by Cody HQ is logged here with its source and license. Free and open licenses only; no
NonCommercial or share-alike assets.

## Fonts (self-hosted in `web/fonts/`)

All three are variable fonts, `latin` subset, served as `woff2` from the same origin. The page makes no request to
Google or any other third party. License: **SIL Open Font License 1.1** for all three; the full text, with each
copyright notice, is kept next to the fonts as `web/fonts/OFL-*.txt`. Source of the files: the stylesheet and files
that `fonts.googleapis.com` / `fonts.gstatic.com` serve to a current Chrome, fetched 2026-10-07. Source of the license
texts: `github.com/google/fonts` (`ofl/<family>/OFL.txt`).

| Family | Used for | File | Version | Copyright | SHA-256 |
|---|---|---|---|---|---|
| DM Sans | body text | `dm-sans-latin.woff2` | v17 | 2014 The DM Sans Project Authors | `9fea608a947e67020c33cad9a6fe3d60c54119dfb8cff87768a8117a15ed7543` |
| JetBrains Mono | numbers, labels | `jetbrains-mono-latin.woff2` | v24 | 2020 The JetBrains Mono Project Authors | `83c005d49d8a6a50474c73a5a36ac0468076e9c4a29da7bdb14995d80560a5be` |
| Pixelify Sans | headings | `pixelify-sans-latin.woff2` | v3 | 2021 The Pixelify Sans Project Authors | `4a5633a0c9c1b73abd133a56d3716c2d8df2ed03cb987346f72194aeb224f382` |

U+2192 (the right arrow) is not in the `latin` subset; the browser falls back to a system font for that one glyph.

## Design source

`docs/design/cody-hq-ui.html` is the original, unmodified UI mockup (authored for this project; uploaded to `main` as
commit `4b6bbdd`). `web/index.html` is the same page with the Google Fonts link replaced by the `@font-face` rules above.

## Container image

`nginx:1.30.5-alpine` (BSD-2-Clause), serving `web/` read-only. See `docker-compose.yml`, service `codyhq-web`.
