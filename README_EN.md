<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/logo-lockup-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/logo-lockup-light.svg">
  <img alt="CutLoom" src="./assets/brand/logo-lockup-light.svg" width="320">
</picture>

<p><strong>A modular AI video-editing delivery kit that compiles talking-head footage into fully editable Jianying Pro (macOS 11.x) drafts</strong></p>

[简体中文](README.md) | **English** | [Technical Reference](docs/TECHNICAL.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-0284C7.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Jianying Pro](https://img.shields.io/badge/Jianying%20Pro-macOS%2011.x-0F172A.svg)](docs/TECHNICAL.md)
[![Claude Code & Codex](https://img.shields.io/badge/AI%20Agent-Skill%20Ready-38BDF8.svg)](SKILL.md)

</div>

---

## What CutLoom does

Hand your talking-head footage and transcript to an AI agent (Claude Code or Codex). CutLoom applies your locked visual profile to run **word-level rough cuts, acoustic alignment, modular motion graphics, and automated QA**, then outputs a **native, editable Jianying Pro (macOS 11.x) project draft**.

- **Built for repeatable commercial delivery, not one-off AI roulette**: Lock your typography, safe zones, pacing, and diagram templates into reusable profiles once, then produce consistent episodes on every new shoot.
- **Always editable by hand**: Main footage, clean audio, rendered overlays, and editable text live on separate tracks. Every piece of copy stays in native text layers so an editor can finish last-minute client tweaks in 2 minutes with a mouse.
- **Native first, code engines where they shine**: Standard captions and transitions compile to native Jianying tracks; complex charts, layouts, and intros route automatically to **HyperFrames / Remotion / OpenFilm** as transparent overlays and assemble back into the same draft.
- **Guardrails in code, not fragile prompts**: Built-in checks catch export-crashing draft structures, unsafe UI/face overlaps, insufficient reading time, and BGM masking before you ever open the editor.

![CutLoom workflow and native Jianying editing tracks](assets/readme/workflow-and-tracks.png)

---

## Install

Give your AI agent the repository URL directly:

```text
Install this skill for me: https://github.com/shangzz2004-glitch/CutLoom
```

Or clone and symlink manually:

```bash
git clone https://github.com/shangzz2004-glitch/CutLoom.git
cd CutLoom
ln -s "$(pwd)/skills/editing-delivery" ~/.codex/skills/editing-delivery     # Codex
ln -s "$(pwd)/skills/editing-delivery" ~/.claude/skills/editing-delivery    # Claude Code
```

---

## How to use

Just describe what you need in plain language:

| Say | What happens |
| --- | --- |
| `Design 3 visual style candidates for this new talking-head channel.` | Extracts frame/copy cues, avoids face & platform UI zones, generates an offline style board, and initializes a reusable Profile once you pick one |
| `Cut this raw talking-head video with the vertical profile and output a Jianying draft.` | Runs word-level rough cut, acoustic alignment, native captions, modular overlays, and export-safety checks, then writes an editable draft |
| `Turn this comparison into a two-column diagram card synced to the spoken words.` | Compiles a diagram template bound to exact post-cut word onset frames with an interactive offline browser preview |
| `Audit this edit plan for long talking-head stretches, short reading time, or loud BGM.` | Runs automated visual pacing and audio masking checks with exact timestamps |

---

## Diagram templates

The offline Studio includes **18 templates and 4 aesthetic themes**. The three spatial templates use a glass stack for architecture, a pillar chart with a floating KPI card for metrics, and a hub with four nodes for system capabilities.

CutLoom rendered these examples from code using its CLI. Graphics and native Jianying text slots are separate, so editors can change the copy and time each entrance to a spoken word.

<table>
  <tr><td colspan="2"><img src="assets/readme/template-iso-glass-stack.png" alt="Four layers of business architecture in optical glass" width="100%"></td></tr>
  <tr>
    <td width="50%"><img src="assets/readme/template-spatial-pillars.png" alt="Five stages of team productivity and a floating KPI card" width="100%"></td>
    <td width="50%"><img src="assets/readme/template-spatial-compass.png" alt="A growth engine connected to four capabilities" width="100%"></td>
  </tr>
</table>

---

## Reuse settings from a reference draft

Run `harvest` to collect animations, transitions, effects, text styles, keyframe curves and audio mix settings. Search them with `kb-query`. Pass one or more `--reference-draft` arguments to `profile-init`, or list files in the spec’s `reference_drafts`. The catalogue is stored with the profile by default. Use `--kb-dir` for a shared catalogue. A failed batch rolls back. Draft verification rejects dense or repeated small gain changes on audio `KFTypeVolume` curves.

## Quick health check

Requires **Jianying Pro 11.x (macOS)**, **Python 3.10+**, **Pillow**, and **FFmpeg / FFprobe**.

```bash
PYTHONPATH=src python3 -B -m editing_kit.cli doctor --json
PYTHONPATH=src python3 -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json
```

Both commands returning `"ok": true` confirms your environment is ready.

---

## Documentation & License

- Full CLI commands, microsecond timeline contract, font/cache manifest bindings, external engine adapters, and custom profile guide: **[docs/TECHNICAL.md](docs/TECHNICAL.md)**
- [3D diagram design specification](docs/3D_DESIGN_SPEC.md)
- Roadmap: **[ROADMAP.md](ROADMAP.md)**
- License: **[MIT](LICENSE)**
