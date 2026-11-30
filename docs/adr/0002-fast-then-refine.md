# 0002: Fast first, refine overnight

**Status:** accepted, 2026-11

## Context
A screenshot should turn into books within seconds, but the most accurate vision models are
slower and cost more. Eventually the strong pass should run on a local GPU that's only free
at night.

## Decision
Each AI route has a fast tier and a strong tier, plus a policy (`fast_then_refine`,
`strong_only`, `fast_only`). The fast tier answers immediately. A persistent job re-reads the
screenshot with the strong tier inside a configurable overnight window, or once a deadline
passes, and reconciles the two readings. Every reading is kept as a versioned extraction.

The overnight pass never silently changes something a person has confirmed or edited. It
leaves a suggestion instead. It never deletes a book either; it flags it.

## Consequences
- Fast and cheap by default, accurate by morning.
- Two readings of every screenshot, plus people's reviews, build a labelled dataset as a
  side effect: the raw material for evaluating or fine-tuning a local model.
- More states to explain in the UI. The review panel shows the screenshot and both readings
  so a flag is never a mystery.
