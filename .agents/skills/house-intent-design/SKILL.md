---
name: house-intent-design
description: >-
  Design, build, or update House Intent (house-intent) web pages, interactive demos,
  or evaluation reports using the repository's DESIGN.md contract and bounded
  site/styles.css API. Use whenever editing site/, creating project pages, or
  auditing House Intent UI and copy.
---

# House Intent Design System

Follow the three-layer design workflow for this repository:

1. **Read the design contract first:** [DESIGN.md](../../../DESIGN.md) owns editorial judgment, verifiable-fact rules, canvas choices, and rejected AI-design reflexes.
2. **Use the bounded stylesheet API:** [site/styles.css](../../../site/styles.css) owns all colors, typography, radii, and layout primitives. Reuse existing CSS variables and component classes rather than adding parallel color palettes or inline one-off styles.
3. **Pair with global Vercel design skills when reviewing:**
   - Use `web-design-guidelines` to audit accessibility, focus states, forms, and responsive overflow.
   - Use `writing-guidelines` to tighten prose and documentation copy.
   - Use `vercel-brand-guidelines` (`vercel.com/design.md`) as a reference when composing new standalone report or comparison layouts.
4. **Verify before finishing:**
   - Run `node --check site/app.js`.
   - Confirm all DOM IDs referenced in `site/app.js` exist in `site/index.html`.
   - Confirm zero em dashes, zero invented latencies/claims, and zero banned hype vocabulary in UI copy.
   - Run `.venv/bin/pytest -q` if repository files outside `site/` were touched.
