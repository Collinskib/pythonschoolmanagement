# Mwalimu Ease — Design System

## /news/ — "The School Gazette" (broadsheet)

The blog reads like a serious education gazette: ink on paper, ruled columns,
one accent. It earns trust by looking like a publication, not a marketing page.

### Palette (restrained)
| Token | Value | Use |
|---|---|---|
| `--nw-paper` | `#faf8f3` | Page ground |
| `--nw-surface` | `#fffdf8` | Masthead/figure surfaces |
| `--nw-ink` | `#1c1813` | Headlines, body ink |
| `--nw-ink-soft` | `#5a5347` | Secondary text |
| `--nw-ink-faint` | `#8b8172` | Datelines, meta |
| `--nw-rule` | `#ddd5c4` | Hairlines |
| `--nw-rule-dark` | `#1c1813` | Masthead/section rules |
| `--nw-teal` | `#103741` | Links, CTAs, spot accent (brand deep) |
| `--nw-teal-hi` | `#1d6f80` | Link hover |

### Type
- **Display**: Fraunces (opsz), weight 500–640, tracking −0.015em. Headlines,
  nameplate, pull quotes, drop cap.
- **Body**: Newsreader 17–18px, line-height ~1.7, measure 68ch.
- **Meta/UI**: Heebo (site chrome face), uppercase, 0.09–0.14em tracking,
  10–11px. Datelines, section labels, nav.

### Signatures
- **Masthead rules**: the nameplate sits between a thick+thin rule pair —
  broadsheet front-page grammar.
- **Ruled datelines**: `CATEGORY · DATE` in small caps under the headline,
  never above it (craft-floor ban on kickers).
- **Column rules**: post lists are separated by hairlines, not boxed cards.
- **Booktabs tables**: top/bottom rules only in article tables.
- **Drop cap** on the article lede paragraph.
- **Pull-quote blockquotes**: centered Fraunces italic between rules — no
  colored border-left.

### Motion
One authored moment: a single fade+rise entrance (400ms,
`cubic-bezier(0.23,1,0.32,1)`, ~60ms stagger). Hover = underline sweep /
colour, gated to fine pointers. `prefers-reduced-motion` keeps opacity only.
No marquee, no bouncing badges.

### Conversion
CTA blocks are ink-on-paper "subscription box" panels — Fraunces heading,
ruled, one solid teal button. Feature-led copy, no invented metrics.
