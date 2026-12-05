# House Intent Design Contract (`DESIGN.md`)

This file is the design authority for House Intent (`house-intent`) web pages, interactive demos, and evaluation reports. It follows a three-layer architecture modeled on Vercel's `design.md`: **judgment and copy rules here**, **bounded visual mechanics in `site/styles.css`**, and **deterministic verification commands below**.

## Brand & editorial judgment

House Intent is a deterministic voice-command router for Home Assistant backed by Jev (TypeSafe System One). Everything written or designed for it must feel **exact, calm, technically literate, and evidence-led**.

- **Lead with mechanism and proof.** Show what happens during a voice turn: the utterance, the single Jev classification, the probability threshold, the safety gate, and the exact Home Assistant service call payload.
- **State only verifiable facts.** Every number, entity ID, config key, CLI flag, and threshold shown in UI copy or interactive demos must exist in this repository (`config/*.toml`, `eval/golden.jsonl`, `src/house_intent/`, `tests/`). Never invent latencies, timings, benchmarks, or customer claims.
- **Keep language concrete.** Use sentence case for headings, buttons, and tabs. Prefer active verbs and exact identifiers (`safety.guard()`, `decide()`, `StubHA`, `HOUSE_INTENT_CONFIG_DIR`).
- **Distinguish safe reads from denied mutations.** When illustrating security rules, pair blocked actuations (`lock.unlock`, obfuscated Jinja script actions, garage covers) with allowed safe counterparts (read-only lock queries, garage lights) so the boundary is unmistakable.

## Canvas rules

Choose the canvas before composing:

| Artifact | Audience job | What leads |
| --- | --- | --- |
| **Marketing / project page** (`site/`) | Decide in seconds what House Intent does and inspect how it routes safely | Headline, primary action, and interactive routing proof in or immediately under the first viewport |
| **Evaluation or benchmark report** | Inspect golden-set accuracy, failures, and policy threshold behavior | Verdict, pass/fail breakdown by tag, and full-width semantic audit table |
| **Interactive tool / demo** (`#playground`) | Test utterances, room context, speaker profiles, and confirmation states | Working controls and live structured JSON / probability output |

## Reject generated-design reflexes

Do not ship any of these in House Intent interfaces:

- All-caps tracked eyebrows, kickers, or overlines above headings (`ARCHITECTURE`, `CAPABILITIES`, `POLICY.PY · ...`).
- Decorative `01`, `02`, `03` or `//` numbering on items that do not have a mandatory user sequence.
- Em dashes (`—`) or spaced hyphens used as dashes in UI prose.
- Redundant subtitles under every heading that merely restate the heading or narrate the controls beneath it.
- Static flavor badges (`NEW`, `BETA`, `LIVE`), pulsing dots not bound to real live state, or fake macOS traffic lights / mic animations.
- Equal-weight stat rows where every metric shouts at the same visual volume (when showing metrics, let the defining figure lead and keep supporting metrics quieter).
- Hype adjectives and adverbs (`seamless`, `effortless`, `automatically`, `cutting-edge`, `unleash`, `battle-tested`).
- Invented demo latencies or fake command output timings.

## Bounded stylesheet API (`site/styles.css`)

Keep visual mechanics anchored to the tokens and primitives in [site/styles.css](./site/styles.css) rather than inventing one-off hex colors, font stacks, or competing surface systems.

### Foundation tokens

- **Surfaces:** `--bg` (`#050507`), `--bg-elevated` (`#0a0a0f`), `--bg-card`, `--bg-card-solid` (`#0d0d13`)
- **Borders:** `--border` (`rgba(255, 255, 255, 0.085)`), `--border-strong` (`rgba(255, 255, 255, 0.16)`)
- **Text:** `--text` (`#fafafa`), `--text-secondary` (`#a1a1aa`), `--text-muted` (`#71717a`)
- **Semantic state accents (use only for real routing/safety state or data):**
  - `--emerald` (`#34d399`): executed, allowed, verified
  - `--rose` (`#fb7185`): refused, safety-blocked, cancelled
  - `--amber` (`#fbbf24`): pending confirmation, clarification threshold
  - `--cyan` (`#38bdf8`): primary signal, active control focus, Jev classification
  - `--indigo` (`#818cf8`) / `--violet` (`#c084fc`): Luna / Hermes fallback, threshold reference
- **Typography:** `--font-sans` (`Inter`, system sans fallback) for prose, headings, labels, and controls; `--font-mono` (`JetBrains Mono`, system monospace fallback) strictly for entity IDs, commands, config keys, probabilities, and JSON payloads. Use `font-variant-numeric: tabular-nums` on aligned numbers.
- **Radii:** `--radius-sm` (`8px`) for controls, `--radius-md` (`14px`) for nested panels, `--radius-lg` (`20px`) for primary workbenches/cards, `--radius-pill` (`9999px`) for primary navigation and pill CTAs.

### Layout & component primitives

- **Shell & containers:** `.container` (max `1160px`), `.nav-shell` / `.nav-pill`, `.section` / `.section-header`, `.footer`
- **Primary actions:** `.btn-primary` (white pill), `.btn-secondary` (hairline glass pill), `.cli-chip` (copyable command pill). Mark external links leaving the site with `↗`; omit arrows on internal links and buttons.
- **Interactive workbench:** `.workbench` (`.spotlight-card`), `.wb-topbar`, `.wb-input-bar` (must retain a visible `<label for="sim-input">`), `.wb-presets`, `.wb-stages` / `.stage-node` (`state-ok`, `state-warn`, `state-block`, `state-skip`, `state-llm`), `.wb-grid` / `.wb-pane`
- **Architecture & safety panels:** `.arch-board` (`.arch-flow` / `.arch-step` / `.arch-detail`), `.safety-panel` (`.safety-cases` / `.safety-inspector`)
- **Capabilities & quickstart:** `.bento-grid` (`.bento-span-7`, `.bento-span-5`, `.bento-span-4`), `.terminal-shell` (`.term-tabs-bar` / `.term-body`)

### Accessibility & responsive invariants

- One descriptive `<h1>`, ordered heading levels (`h1` -> `h2` -> `h3`), landmark tags (`header`, `nav`, `main`, `footer`).
- Every `<input>` and `<select>` keeps a visible `<label>` bound via `for`/`id` or wrapping `<label>`.
- Every icon-only or stateful toggle button provides an accessible name and `aria-pressed` / `aria-selected` state.
- Code blocks and pipelines scroll horizontally inside their own container (`overflow-x: auto`) and never cause page-level horizontal overflow at `390px` mobile width.
- Respect `prefers-reduced-motion: reduce` for canvas motion and transitions.

## Evaluation & verification loop

Before finishing any UI or copy change to `site/`, run this deterministic verification pass:

1. **Syntax & DOM integrity:**
   ```bash
   node --check site/app.js
   ```
   Verify every `document.getElementById(...)` in `site/app.js` exists in `site/index.html`, and `site/favicon.svg` parses as valid XML.
2. **Copy & anti-slop audit:**
   Verify zero em dashes (`—`), zero chained `·` status strings, zero banned hype words, and zero invented timings/metrics in `site/index.html` and `site/app.js`.
3. **Repo regression check:**
   ```bash
   .venv/bin/pytest -q
   ```
   Confirm all offline unit tests remain green.
4. **Live smoke check (when Tailscale Serve is active):**
   Confirm your Tailscale Serve URL for the site (`https://<machine>.<tailnet>.ts.net:<port>/`) returns `HTTP/2 200`.
