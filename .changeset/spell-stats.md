---
"delvemoar": patch
---

### Added

- API: a spell's detail now has `content.stats`, its rules as values a
  client can use without parsing text: casting time, range, components
  (with the material's cost in gold pieces, and whether it is
  consumed), duration, attack, saving throw, damage and healing with
  how each grows at higher levels, and area. Every SRD spell has it,
  in both editions, checked against the spell's description. The
  fields it sits beside are unchanged. (#178)
