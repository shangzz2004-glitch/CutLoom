# CutLoom

[中文](./README.md) | [English](./README.en.md)

**An open, modular AI video-editing backbone built for commercial talking-head delivery.**

CutLoom turns a team's proven visual guidelines, diagram templates, and review feedback into reusable profiles, routes each segment to the right rendering engine, and compiles **clean, re-editable native Jianying (macOS 11.x) project drafts** where rendered graphics and editable native text tracks stay strictly separated.

---

## Why CutLoom

Most AI video editors are built for one-off creative experiments and export a locked MP4. Commercial talking-head production (corporate channels, knowledge IPs, agency batches) runs on different rules:

- **Repeatability over one-off novelty**: Once a client approves a visual system (typography, layout, safe zones, pacing), the real job is reproducing that exact standard across episode 1 to episode 100 regardless of who edits it.
- **Keep small tweaks on the mouse**: Asking an AI agent to nudge a line of text or loosen a two-frame breath cut often takes five minutes of prompt-code-rerender loops. Opening a native project file and dragging it with a mouse takes two minutes.
- **Practical editor ergonomics**: Existing open-source editors with editable project formats still lag far behind Jianying in day-to-day editing feel. Handing human editors a native draft in the tool they already move fastest in is far more practical.
- **Why not feed project JSONs directly to an LLM**: Editing project files easily span tens of thousands of JSON lines with fragile implicit constraints. Raw LLM edits frequently cause export crashes at 99%, word-timing drift, text overflow over faces/platform UI, and forgotten review rules. CutLoom delegates 80% of deterministic, zero-tolerance work to code and offline checks, leaving the LLM to focus on the 20% semantic judgment it does best.

---

## How It Works: A Calibrated Production Backbone

CutLoom is **profile-driven and calibrated**, not a one-click black box. A team adopts it in three stages:

1. **Define the standard (`Profile`)**: Preview 2–3 style candidates directly over source keyframes (`style-preview`), lock typography, safe areas, motion feel, and allowed engines into a versioned `Profile`.
2. **Run the pipeline**: Feed raw talking-head footage and word-level transcripts to run rough cuts, acoustic alignment, content-based engine routing (`select-framework`), offline QA (`qa-check`), and alpha verification, producing an 80%–90% finished native draft for quick human polish.
3. **Feed back review notes**: Turn recurring review rejections into deterministic checks (`qa-check` / regression rules) and log taste decisions into each profile's `cases/` library so the backbone gets more reliable over time.

---

## Architecture

```mermaid
flowchart TB
    A["Layer 1: Unified Spec & Standards<br/>Account Profile + EditPlan (word-level timeline & packaging) + Aesthetics Guide"]
    B["Layer 2: Content-Driven Engine Routing (select-framework)<br/>Native subtitles & motion | HyperFrames typography | Remotion data charts | OpenFilm code intros"]
    C["Layer 3: Offline QA & Native Assembly<br/>Word-onset cues + 135-case text regression + qa-check + alpha verification → Native multi-track draft"]
    A --> B --> C
```

### Repository Layout

| Layer | Path | Responsibility |
| --- | --- | --- |
| Workflow & Aesthetics | `skills/editing-delivery/`, `aesthetics/` | Cut decisions, discourse-to-layout rules, pacing budgets, review calibration |
| Example Profiles | `profiles/<profile_id>/` | 3 sanitized starter profiles (`talking-head-vertical`, `editorial-landscape`, `commercial-montage`) |
| Core Compiler & QA | `src/editing_kit/` | JSON schemas, rough cut, acoustic alignment, router, native draft writer & verifier |
| External Engines | `engines/{hyperframes,remotion,openfilm}/` | Adapter entry points, conventions, and license notes |

---

## Quick Start (3 Minutes)

Requirements: **macOS Jianying Pro 11.x**, **Python 3.10+**, **Pillow**, **FFmpeg**, and **FFprobe**.

```sh
git clone https://github.com/shangzz2004-glitch/CutLoom.git
cd CutLoom

# 1. Environment & engine diagnostics
PYTHONPATH=src python3 -B -m editing_kit.cli doctor --json

# 2. Validate sample EditPlan schema
PYTHONPATH=src python3 -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json

# 3. Run unit test suite
python3 -B -m unittest discover -s tests/unit -v
```

Both CLI commands returning `"ok": true` confirm the environment is ready. To install the `editing-kit` console entry point locally:

```sh
python3 -m pip install --no-index --no-build-isolation --no-deps .
```

### Core CLI Pipeline

```sh
# Style preview & profile initialization
editing-kit style-preview tests/fixtures/style-candidates-sample.json --out preview-samples --json
editing-kit profile-init selected.json --out-dir profiles --json
editing-kit profile-check <profile_id> --json

# Word-level acoustic alignment & engine routing
editing-kit align-audio --audio voice.wav --transcript rough_cut_transcript.json --fps 25 --out aligned_transcript.json --json
editing-kit select-framework --plan plan.json

# Interactive browser Studio & 135-case offline text regression (15 diagram templates)
editing-kit template-list --json
editing-kit template-studio parallel_stack --profile talking-head-vertical --out review/film.html
editing-kit template-regress --profile all --template all --out review-regress --json

# Offline pacing/audio QA & safe draft build/verify (always writes to a new directory)
editing-kit qa-check --plan plan.json --voice voice.wav --bg bg.wav --json
editing-kit build plan.json --policy profile --out ./output-draft --dry-run --json
editing-kit build plan.json --policy profile --out ./output-draft --json
editing-kit verify ./output-draft --policy profile --json
```

For full field specifications, asset manifest bindings, word-onset `cues.json`, and external overlay compositing details, see the [Chinese Technical Guide](./docs/TECHNICAL.md) and [Protocol Dictionary](src/editing_kit/jianying/protocols/macos-11x/protocol-dictionary.md).

---

## Scope & Compliance

- **Best fit**: Commercial talking-head production, recurring educational/IP channels, and engineering-minded editing teams standardizing batch delivery.
- **Not built for**: Cinema/narrative filmmaking or zero-setup consumer one-click apps.
- **Compliance boundaries**:
  - Reads and writes plaintext local draft JSON for **macOS Jianying Pro 11.x** only. Contains no binary reverse engineering, decryption, process injection, or paywall/VIP bypasses.
  - Bundles **no** proprietary fonts, official effect caches, or copyrighted media. Users bind their own licensed local assets via `plan.assets.json` or environment variables.
  - Upstream `EditPlan` schemas and templates are decoupled from the target exporter, keeping the door open for open standards such as FCPXML / OpenTimelineIO.
  - Optional external engines (such as **Remotion**) carry their own licenses; verify commercial licensing requirements for your team before production use.

---

## Credits

CutLoom builds on or integrates with:
- [FFmpeg / FFprobe](https://ffmpeg.org/)
- [Pillow](https://python-pillow.org/)
- [Remotion](https://www.remotion.dev/)
- OpenFilm & HyperFrames adapter conventions

## License

Released under the [MIT License](./LICENSE).
