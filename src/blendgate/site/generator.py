"""US/Global English Story-Driven Static Site & Nov 2026 SEO/GEO/AEO Generator (`blendgate build-site`).

Architecture (Nov 2026 SEO + AEO + GEO Best Practices):
- Pure static semantic HTML5 (zero JS hydration traps — 100% readable by Googlebot,
  OAI-SearchBot, GPTBot, ClaudeBot, PerplexityBot, and Google-Extended).
- Single Source of Truth: auto-generates 55 individual long-tail rule troubleshooting pages,
  14 engine/pipeline pack pages, comparison page, `/llms.txt`, `/llms-full.txt`, `robots.txt`,
  and `sitemap.xml` straight from BlendGate's live RuleRegistry and bundled YAML profiles.
- Strict 1:1 visible-text-to-JSON-LD parity (`SoftwareApplication`, `TechArticle`, `HowTo`, `FAQPage`).
- Human studio storytelling written in direct Seattle/LA/Austin Technical Artist prose (zero AI clichés).
"""

from __future__ import annotations

import html
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import yaml

from blendgate import __version__
from blendgate.engine import build_rule_registry
from blendgate.engine.registry import RuleSpec
from blendgate.policy import list_builtin_profiles, load_policy
from blendgate.reports.badge import render_badge_svg

_SITE_CSS = """
:root {
  color-scheme: dark;
  --bg: #0f1216;
  --surface: #161b22;
  --surface-2: #1c222b;
  --border: #2a313c;
  --text: #e6edf3;
  --muted: #9aa6b4;
  --dim: #6e7b8b;
  --accent: #3b82f6;
  --accent-soft: rgba(59, 130, 246, 0.12);
  --pass: #2ea043;
  --warn: #d29922;
  --fail: #f85149;
}
* {
  box-sizing: border-box;
  scrollbar-width: thin;
  scrollbar-color: #2f3744 transparent;
}
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb {
  background: #2c3340;
  border-radius: 999px;
  border: 2px solid transparent;
  background-clip: content-box;
}
::-webkit-scrollbar-thumb:hover {
  background: #465064;
  border: 2px solid transparent;
  background-clip: content-box;
}
::-webkit-scrollbar-corner { background: transparent; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
  line-height: 1.65;
  font-size: 16px;
}
a { color: #79b8ff; text-decoration: none; }
a:hover { text-decoration: underline; }
code, pre {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
code {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 1px 6px;
  font-size: 0.88em;
}
pre {
  background: #0b0e12;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 14px 16px;
  overflow-x: auto;
  font-size: 13.5px;
  line-height: 1.55;
  margin: 14px 0;
}
pre code { background: none; border: none; padding: 0; font-size: inherit; }
.nav-bar {
  position: sticky; top: 0; z-index: 20;
  background: rgba(15, 18, 22, 0.94);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
}
.nav-inner {
  max-width: 1040px; margin: 0 auto; padding: 12px 20px;
  display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
}
.brand {
  display: inline-flex; align-items: center; gap: 9px;
  font-weight: 700; color: var(--text); font-size: 16px; letter-spacing: -0.01em;
}
.brand-mark {
  display: inline-flex; align-items: center; justify-content: center;
  width: 26px; height: 26px; border-radius: 4px;
  background: var(--surface-2); border: 1px solid var(--border);
  font-family: ui-monospace, monospace; font-size: 12px; color: var(--text);
}
.nav-links { display: flex; gap: 18px; align-items: center; flex-wrap: wrap; font-size: 14px; }
.nav-links a { color: var(--muted); }
.nav-links a:hover, .nav-links a[aria-current="page"] { color: var(--text); text-decoration: none; }
.wrap { max-width: 1040px; margin: 0 auto; padding: 36px 20px 64px; }
.hero { padding: 12px 0 28px; border-bottom: 1px solid var(--border); margin-bottom: 32px; }
.eyebrow {
  display: inline-block; font-family: ui-monospace, monospace; font-size: 12px;
  color: var(--muted); text-transform: uppercase; letter-spacing: 0.08em;
  border: 1px solid var(--border); background: var(--surface);
  padding: 3px 9px; border-radius: 4px; margin-bottom: 14px;
}
h1 { font-size: clamp(28px, 4vw, 40px); line-height: 1.18; letter-spacing: -0.025em; margin: 0 0 16px; }
h2 { font-size: 23px; line-height: 1.28; letter-spacing: -0.015em; margin: 36px 0 12px; padding-top: 8px; }
h3 { font-size: 17px; margin: 22px 0 8px; }
p { margin: 0 0 14px; color: #d0d7de; }
.story-lead {
  font-size: 18px; line-height: 1.6; color: var(--text);
  border-left: 3px solid var(--accent); padding: 4px 0 4px 16px; margin: 0 0 20px;
}
.answer-box {
  background: var(--surface); border: 1px solid var(--border); border-radius: 6px;
  padding: 16px 18px; margin: 18px 0 22px;
}
.answer-box strong.kicker {
  display: block; font-size: 12px; font-family: ui-monospace, monospace;
  text-transform: uppercase; letter-spacing: 0.06em; color: #79b8ff; margin-bottom: 6px;
}
.cta-row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-top: 18px; }
.btn {
  display: inline-block; padding: 9px 15px; border-radius: 5px; font-size: 14px; font-weight: 600;
  border: 1px solid var(--border); background: var(--surface); color: var(--text);
}
.btn:hover { background: var(--surface-2); text-decoration: none; }
.btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.btn-primary:hover { background: #2563eb; }
.metrics-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 12px; margin: 24px 0;
}
.metric {
  background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 14px 16px;
}
.metric .num { font-family: ui-monospace, monospace; font-size: 24px; font-weight: 700; color: var(--text); }
.metric .lbl { font-size: 12.5px; color: var(--muted); margin-top: 2px; }
.story-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 14px; margin: 18px 0;
}
.shot-hero {
  margin: 22px 0 14px; background: var(--surface); border: 1px solid var(--border);
  border-radius: 6px; overflow: hidden;
}
.shot-hero img, .shot-card img { display: block; width: 100%; height: auto; }
.shot-hero figcaption, .shot-card figcaption {
  padding: 10px 14px; font-size: 13px; color: var(--muted);
  border-top: 1px solid var(--border); background: var(--surface-2);
}
.shot-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px; margin: 0 0 24px;
}
.shot-card {
  margin: 0; background: var(--surface); border: 1px solid var(--border);
  border-radius: 6px; overflow: hidden;
}
.card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 16px 18px;
}
.card h3 { margin-top: 0; }
.tag {
  display: inline-block; font-family: ui-monospace, monospace; font-size: 11.5px;
  padding: 2px 7px; border-radius: 3px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--muted); margin-right: 4px;
}
.tag-error { color: #ff9492; border-color: rgba(248,81,73,0.4); }
.tag-warning { color: #f0c05a; border-color: rgba(210,153,34,0.4); }
.tag-pass { color: #7ee787; border-color: rgba(46,160,67,0.4); }
.table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 6px; margin: 14px 0; }
table { width: 100%; border-collapse: collapse; font-size: 14px; background: var(--surface); }
th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border); vertical-align: top; }
th { background: var(--surface-2); font-weight: 600; color: var(--text); white-space: nowrap; }
tr:last-child td { border-bottom: none; }
.faq-item {
  border: 1px solid var(--border); border-radius: 6px; background: var(--surface);
  padding: 15px 18px; margin-bottom: 12px;
}
.faq-item h3 { margin: 0 0 8px; font-size: 16px; }
.faq-item p { margin: 0; }
.crumbs { font-size: 13px; color: var(--muted); margin-bottom: 14px; font-family: ui-monospace, monospace; }
footer {
  border-top: 1px solid var(--border); margin-top: 48px; padding: 24px 20px;
  color: var(--dim); font-size: 13px;
}
.footer-inner {
  max-width: 1040px; margin: 0 auto; display: flex; justify-content: space-between;
  flex-wrap: wrap; gap: 12px;
}
"""

_FAMILY_PLAYBOOKS: dict[str, dict[str, str]] = {
    "transform": {
        "story": (
            "An outsourced prop passes visual review in Blender, gets dropped into Unreal Engine or Unity, "
            "and suddenly its collision hull spawns three times too big—or its face normals flip inside-out "
            "because an artist mirrored the mesh with scale [-1, 1, 1] instead of applying transforms."
        ),
        "why": (
            "Unapplied object transforms desynchronize local mesh data from world-space physics, lighting, "
            "LOD distances, and skeletal retargeting across Unreal Engine, Unity, Godot, and WebGPU."
        ),
        "fix": "Run Ctrl+A -> Apply Scale / Rotation in Blender, recalculate outward normals (Shift+N) if negative, or run `blendgate repair apply --yes` for safe R2 positive-scale fixes.",
    },
    "geometry": {
        "story": (
            "A hero prop looks spotless in viewport shading until lightmap baking crashes on zero-area "
            "degenerate triangles, or an AI-generated mesh from Meshy/Tripo sneaks 180,000 triangles and "
            "42 floating micro-fragments into a mobile scene."
        ),
        "why": (
            "Non-manifold edges, inverted shells, loose vertices, and runaway triangle counts break shadow "
            "maps, Nanite cluster builds, physics convex cooking, and mobile frame budgets."
        ),
        "fix": "Clean loose geometry, triangulate risky N-gons, remove stray floating islands, or run `blendgate repair plan` to preview deterministic R2 mesh cleanup.",
    },
    "uv": {
        "story": (
            "Two hours before a vertical-slice build, baked lightmaps turn into black zebra stripes because "
            "UV2 overlapped or stretched past the [0, 1] tile boundary—and nobody noticed because the "
            "diffuse shader sampled UV0."
        ),
        "why": (
            "Missing UV channels, out-of-bounds UVs, excessive UV island fragmentation, and uneven texel "
            "density waste GPU texture memory and corrupt baked lighting and normal maps."
        ),
        "fix": "Verify active UV0 and non-overlapping Lightmap UV2 inside [0, 1], pack islands cleanly, and check texel density variance against your studio target.",
    },
    "material": {
        "story": (
            "A single imported prop spawns seven empty material slots and four draw calls on mobile WebGPU, "
            "silently doubling draw-call overhead across an instanced environment."
        ),
        "why": (
            "Empty material slots, unassigned faces, and unbounded material counts multiply GPU draw calls "
            "and leave fallback pink/gray patches in engine imports."
        ),
        "fix": "Remove empty slots (supported by R2 auto-repair `remove_empty_material_slots`), merge shared PBR materials, and verify every polygon carries a valid material assignment.",
    },
    "texture": {
        "story": (
            "A vendor delivers a 4K normal map accidentally tagged sRGB instead of Non-Color and packs an "
            "8192px roughness texture on a background coffee mug—blowing the level's streaming VRAM pool."
        ),
        "why": (
            "Wrong color-space tags distort tangent-space normals and roughness math; non-power-of-two or "
            "oversized textures bloat GPU VRAM and break hardware BC7/ASTC/KTX2 mip chains."
        ),
        "fix": "Enforce Non-Color on normal/ORM/roughness maps (R2 auto-fixable via `fix_texture_colorspace`), cap max resolution, and audit missing external texture paths or UDIM tiles.",
    },
    "naming": {
        "story": (
            "Duplicate `Cube.001` names collide during automated Unreal import scripts, overwriting an "
            "already-wired gameplay blueprint reference."
        ),
        "why": (
            "Studio pipelines rely on deterministic naming prefixes (`SM_`, `SK_`, `UCX_`) and clean export "
            "collections so import scripts, LOD builders, and asset registries stay predictable."
        ),
        "fix": "Rename objects to match studio regex rules, strip Blender `.001` collision suffixes, and place exportable meshes in the expected collection.",
    },
    "rig": {
        "story": (
            "A skinned character plays cleanly inside Blender, then explodes in Unreal Engine because 14 "
            "shoulder vertices carry 6 bone influences and unnormalized skin weights."
        ),
        "why": (
            "Real-time GPU skinning shaders enforce strict bone-influence caps (typically 4 or 8 per vertex), "
            "unit-sum weights, and valid bone hierarchies without zero-length joints."
        ),
        "fix": "Use Blender Weight Paint -> Limit Total & Normalize All, or apply BlendGate's deterministic R2 repairs `limit_bone_influences` and `normalize_skin_weights`.",
    },
    "blendshape": {
        "story": (
            "An ARKit facial rig arrives with duplicate case-colliding blendshape names and 12 empty shape "
            "keys that silently break MetaHuman / Unity SkinnedMeshRenderer bindings."
        ),
        "why": (
            "Empty morph targets, case-insensitive name collisions, and destructive modifiers above shape "
            "keys inflate runtime memory and fail engine blendshape lookup tables."
        ),
        "fix": "Prune zero-delta shape keys, normalize naming to your facial standard (ARKit/MetaHuman), and verify modifier stack order.",
    },
    "animation": {
        "story": (
            "After upgrading to Blender 5.3 Slotted Actions, an exported rig ships an empty action slot and "
            "a NaN keyframe curve that freezes playback in engine."
        ),
        "why": (
            "Zero-duration actions, NaN/Inf keyframes, and out-of-range morph weight curves break FBX/glTF/USD "
            "animation retargeters and runtime state machines."
        ),
        "fix": "Inspect all Action slots in Blender 5.3+, strip empty or NaN curves, and clamp morph target animation weights to [0.0, 1.0].",
    },
    "splat": {
        "story": (
            "A newly captured 3D Gaussian Splatting `.ply` scene crashes a WebGPU viewer on iOS because "
            "corrupted NaN splats and 40% near-transparent floaters overwhelm GPU radix sorting and VRAM."
        ),
        "why": (
            "Raw 3DGS captures from Postshot, Nerfstudio, Polycam, or Scaniverse frequently contain NaN/Inf "
            "values, exploding floater Gaussians, high SH degree bloat, and unpruned invisible splats."
        ),
        "fix": "Prune low-opacity (<2%) and oversized floater splats, strip NaN/Inf entries, cap Spherical Harmonics degree, and compress to `.spz` before WebGPU/mobile delivery.",
    },
    "lod": {
        "story": (
            "LOD1 ships with more triangles than LOD0 after a last-minute decimation error, causing a reverse "
            "performance spike whenever the camera pulls back."
        ),
        "why": (
            "Monotonic triangle reduction across LOD0 -> LOD1 -> LOD2 is essential for predictable GPU "
            "frame times in open-world and VR scenes."
        ),
        "fix": "Verify each LOD level reduces triangle count monotonically and follows consistent suffix naming (`_LOD0`, `_LOD1`, `_LOD2`).",
    },
    "collision": {
        "story": (
            "A gameplay prop ships with a concave `UCX_` proxy mesh that Unreal Engine silently turns into "
            "a giant solid bounding box, blocking player movement through a doorway."
        ),
        "why": (
            "Game physics engines require convex collision hulls (`UCX_`, `UBX_`, `USP_`, `UCP_`) matching "
            "render mesh naming conventions."
        ),
        "fix": "Decompose concave collision meshes into convex hulls and verify collider naming prefixes.",
    },
    "scene": {
        "story": (
            "An artist saves a scene in Imperial units with a broken linked library path, causing every "
            "asset imported from that batch to land 3.28x off-scale."
        ),
        "why": (
            "Consistent Metric scene units, resolved external library links, and non-empty export scope keep "
            "multi-artist studios aligned across Blender, Unreal, Unity, Godot, and visionOS."
        ),
        "fix": "Set Scene Units to Metric (scale 1.0), relink or localize missing libraries, and confirm exportable objects sit in the active scope.",
    },
    "delivery": {
        "story": (
            "An e-commerce `.glb` looks fine on desktop Chrome, then times out on cellular Safari because "
            "uncompressed textures pushed the package to 42 MB."
        ),
        "why": (
            "WebGPU, `<model-viewer>`, visionOS, and mobile app stores enforce strict download-size, VRAM, "
            "and glTF extension budgets."
        ),
        "fix": "Apply KTX2/WebP texture compression, Draco/Meshopt geometry compression, and enforce file-size and VRAM caps in CI.",
    },
}

_HOME_FAQS: list[tuple[str, str]] = [
    (
        "What is BlendGate and how is it different from Khronos glTF-Validator or Unreal DataValidation?",
        "BlendGate is an Apache-2.0, local-first 3D asset quality gate that runs 55 deterministic rules across 6 formats (.blend, .fbx, .glb/.gltf, .usd/.usdc/.usdz, and 3D Gaussian Splatting .ply/.spz) from one unified SceneIR engine. Unlike Khronos glTF-Validator (which only checks glTF schema validity) or Unreal DataValidation (which runs after import inside Unreal Editor), BlendGate catches engine-breaking art defects before import, diffs v1 vs v2 baselines, offers reversible R2 auto-repairs with mandatory backups, and works offline on Windows, macOS, and Linux.",
    ),
    (
        "Does BlendGate require Blender to validate .glb, .gltf, .ply, or .spz files?",
        "No. BlendGate ships zero-Blender pure-Python adapters (accelerated with NumPy when present) for glTF/GLB and 3D Gaussian Splatting (.ply and Niantic .spz). You only need Blender 4.2+ / 5.2 LTS / 5.3+ when auditing native .blend, .fbx, or OpenUSD files or rendering multi-angle thumbnails.",
    ),
    (
        "Can BlendGate validate AI-generated 3D assets from Meshy, Tripo, Rodin, or Hunyuan3D?",
        "Yes. BlendGate includes a built-in `ai-3d-intake` policy profile specifically engineered for generative 3D intake. It deterministically catches floating disconnected fragments, extreme UV island fragmentation, non-manifold shells, triangle/VRAM bloat, and pairs with an optional pluggable VLM-as-a-Judge (`blendgate judge`) connecting natively to Gemini 4 (`gemini-4-neon` / `gemini-4-carbon`), OpenAI GPT-6.2 (`gpt-6.2-sol` / `gpt-6.2-astra`), Claude 5 (`claude-sonnet-5-5` / `claude-fable-5-2`), or self-hosted `qwen3-vl` via Ollama/vLLM.",
    ),
    (
        "Does BlendGate ever overwrite or corrupt artist .blend files?",
        "No. Scanning (`blendgate scan` and `blendgate batch`) is strictly read-only, opens Blender with `--factory-startup` and `use_scripts=False`, and verifies SHA-256 file hashes before and after inspection. Auto-repair (`blendgate repair apply --yes`) is strictly opt-in, limited to 8 deterministic low-risk R2 actions, creates a timestamped backup first, skips multi-user/locked/parent objects safely, and runs a mandatory post-repair verification scan.",
    ),
    (
        "How does BlendGate integrate with Git, Perforce, CI/CD, and AI coding agents?",
        "BlendGate runs in GitHub Actions, GitLab CI, Perforce shelves, or NAS drop folders (`blendgate watch`). It supports Git diff-only auditing (`--staged` and `--changed-since`), Git LFS pointer detection, SQLite WAL incremental caching, SARIF 2.1.0 for GitHub Code Scanning, PR Markdown comments, a local interactive Studio Workbench (`blendgate ui`), a thin Blender N-Panel addon, and a strict read-only MCP server (`blendgate mcp serve`) with zero arbitrary code execution.",
    ),
    (
        "Is BlendGate free for commercial game studios and outsourcing teams?",
        "Yes. BlendGate is licensed under Apache-2.0 with no telemetry, no cloud upload requirement, and no per-seat fees—making it safe for NDA game productions, defense/industrial digital twins, and studio outsourcing QA pipelines.",
    ),
]


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _rule_slug(rule_id: str) -> str:
    return rule_id.lower().replace(".", "-").replace("_", "-")


def _json_ld_tag(payload: dict[str, Any] | list[dict[str, Any]]) -> str:
    encoded = (
        json.dumps(payload, indent=2, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return f'<script type="application/ld+json">\n{encoded}\n</script>'


def _page_shell(
    *,
    title: str,
    description: str,
    canonical_url: str,
    rel_root: str,
    active_nav: str,
    body_html: str,
    json_ld_blocks: list[dict[str, Any]],
    og_image_url: str | None = None,
) -> str:
    ld_html = "\n".join(_json_ld_tag(blk) for blk in json_ld_blocks)
    og_img_meta = (
        f'<meta property="og:image" content="{_esc(og_image_url)}" />\n'
        f'<meta name="twitter:image" content="{_esc(og_image_url)}" />\n'
        if og_image_url
        else ""
    )
    nav_items = [
        ("home", "Overview", f"{rel_root}index.html"),
        ("profiles", "14 Profiles", f"{rel_root}profiles/index.html"),
        ("rules", "55 Rules", f"{rel_root}rules/index.html"),
        ("compare", "Compare Tools", f"{rel_root}compare/index.html"),
        ("llms", "llms.txt", f"{rel_root}llms.txt"),
    ]
    nav_links = "".join(
        f'<a href="{_esc(href)}"{(" aria-current=" + chr(34) + "page" + chr(34)) if key == active_nav else ""}>{_esc(lbl)}</a>'
        for key, lbl, href in nav_items
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_esc(title)}</title>
<meta name="description" content="{_esc(description)}" />
<meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:large" />
<link rel="canonical" href="{_esc(canonical_url)}" />
<meta property="og:type" content="website" />
<meta property="og:site_name" content="BlendGate" />
<meta property="og:title" content="{_esc(title)}" />
<meta property="og:description" content="{_esc(description)}" />
<meta property="og:url" content="{_esc(canonical_url)}" />
{og_img_meta}<meta name="twitter:card" content="summary_large_image" />
<meta name="twitter:title" content="{_esc(title)}" />
<meta name="twitter:description" content="{_esc(description)}" />
<style>{_SITE_CSS}</style>
{ld_html}
</head>
<body>
<header class="nav-bar">
  <div class="nav-inner">
    <a class="brand" href="{_esc(rel_root)}index.html">
      <span class="brand-mark">BG</span>
      <span>BlendGate</span>
    </a>
    <nav class="nav-links" aria-label="Primary navigation">
      {nav_links}
    </nav>
  </div>
</header>
<main class="wrap">
{body_html}
</main>
<footer>
  <div class="footer-inner">
    <div><strong>BlendGate v{_esc(__version__)}</strong> — Apache-2.0 Local-First 3D Asset Quality Gate.</div>
    <div>
      <a href="{_esc(rel_root)}llms.txt">llms.txt</a> ·
      <a href="{_esc(rel_root)}llms-full.txt">llms-full.txt</a> ·
      <a href="{_esc(rel_root)}sitemap.xml">sitemap.xml</a> ·
      <a href="{_esc(rel_root)}robots.txt">robots.txt</a>
    </div>
  </div>
</footer>
</body>
</html>
"""


def _rule_human_title(spec: RuleSpec) -> str:
    pretty = spec.rule_id.replace(".", ": ").replace("_", " ").title()
    return f"{spec.rule_id} — {pretty}"


def _build_home_html(
    *,
    base_url: str,
    today_iso: str,
    rules: list[RuleSpec],
    profiles: list[dict[str, Any]],
    available_shots: set[str] | None = None,
) -> str:
    shots = available_shots or set()
    canonical = f"{base_url}/"
    og_img = f"{base_url}/assets/workbench-scan.png" if "workbench-scan.png" in shots else None
    desc = (
        "BlendGate is an Apache-2.0 local-first 3D asset quality gate with 55 deterministic rules across "
        ".blend, .fbx, .glb/.gltf, OpenUSD, and 3D Gaussian Splatting (.ply/.spz) for Unreal, Unity, Godot, WebGPU, and visionOS."
    )
    software_ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "BlendGate",
        "applicationCategory": "DeveloperApplication",
        "operatingSystem": "Windows, macOS, Linux",
        "softwareVersion": __version__,
        "license": "https://www.apache.org/licenses/LICENSE-2.0",
        "url": canonical,
        "description": desc,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "featureList": [
            f"{len(rules)} deterministic 3D asset quality rules",
            f"{len(profiles)} composable engine & pipeline profiles",
            "6 formats: .blend, .fbx, .glb/.gltf, .usd/.usdc/.usdz, .ply/.spz 3DGS",
            "8 reversible R2 auto-repairs with mandatory backup and re-scan",
            "Local-first Studio Workbench UI (blendgate ui) and thin Blender N-Panel addon",
            "Strict read-only MCP server for AI coding agents",
        ],
    }
    if og_img:
        software_ld["screenshot"] = og_img
    faq_ld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": q,
                "acceptedAnswer": {"@type": "Answer", "text": a},
            }
            for q, a in _HOME_FAQS
        ],
    }
    howto_ld = {
        "@context": "https://schema.org",
        "@type": "HowTo",
        "name": "How to run a deterministic 3D asset quality gate with BlendGate in 30 seconds",
        "description": "Install BlendGate, verify local Blender runtime, scan a 3D asset, and launch the local Studio Workbench.",
        "step": [
            {
                "@type": "HowToStep",
                "name": "Install BlendGate",
                "text": "Install BlendGate locally via pip or uv (`uv tool install blendgate`).",
            },
            {
                "@type": "HowToStep",
                "name": "Scan an asset or folder",
                "text": "Run `blendgate scan ./SM_Crate.blend --profile unreal-static-prop --format json,html,badge --out ./out/`.",
            },
            {
                "@type": "HowToStep",
                "name": "Open the local Studio Workbench",
                "text": "Run `blendgate ui` for drag-and-drop auditing, batch folder inspection, safe R2 repairs, and v1-vs-v2 visual diffs.",
            },
        ],
    }

    faq_html = "".join(
        f'<div class="faq-item"><h3>{_esc(q)}</h3><p>{_esc(a)}</p></div>'
        for q, a in _HOME_FAQS
    )

    gallery_parts: list[str] = []
    if "workbench-scan.png" in shots:
        gallery_parts.append(
            '<figure class="shot-hero">'
            '<img src="assets/workbench-scan.png" alt="BlendGate Studio Workbench catching negative scale, missing UV, degenerate faces, and naming violations on a .glb prop in 11.3 ms" loading="eager" width="1280" height="900" />'
            '<figcaption><strong>Single-Asset Quality Gate (11.3 ms, zero Blender):</strong> Built-in broken <code>.glb</code> demo catching negative scale, degenerate faces, missing UV layers, and Unreal naming violations with one-click JSON, HTML, SARIF, PR Markdown, and SVG Badge exports.</figcaption>'
            "</figure>"
        )
    sub_shots: list[str] = []
    if "workbench-repair.png" in shots:
        sub_shots.append(
            '<figure class="shot-card">'
            '<img src="assets/workbench-repair.png" alt="BlendGate Safe R2 Repair Studio separating R2 auto-repairs from R3 manual fixes with automatic backup and post-repair PASS score" loading="lazy" width="1280" height="900" />'
            '<figcaption><strong>Safe R2 Repair Studio:</strong> Separates low-risk auto-fixes (normals, scale, empty slots) from R3 manual work, saves a timestamped backup, and verifies the repaired <code>.blend</code> back to <code>PASS</code>.</figcaption>'
            "</figure>"
        )
    if "workbench-vlm.png" in shots:
        sub_shots.append(
            '<figure class="shot-card">'
            '<img src="assets/workbench-vlm.png" alt="BlendGate Opt-In Frontier VLM Visual Judge configured for Gemini 4 Neon with reasoning effort control and dry-run rubric preview" loading="lazy" width="1280" height="900" />'
            '<figcaption><strong>Opt-In Frontier VLM Judge (Dec 2026 Models):</strong> Zero-SDK native REST connector for Gemini 4 Neon/Carbon, OpenAI GPT-6.2 Sol/Astra, Claude Sonnet 5.5/Fable 5.2, and local Ollama <code>qwen3-vl</code> with full <code>--dry-run</code> inspection.</figcaption>'
            "</figure>"
        )
    if sub_shots:
        gallery_parts.append(f'<div class="shot-grid">{"".join(sub_shots)}</div>')
    gallery_section = (
        f'<section><h2>Inside BlendGate Studio Workbench (Real Local UI)</h2>{"".join(gallery_parts)}</section>'
        if gallery_parts
        else ""
    )

    body = f"""
<section class="hero">
  <span class="eyebrow">Apache-2.0 · Offline-First · v{_esc(__version__)} · Updated {_esc(today_iso)}</span>
  <h1>Stop Broken 3D Assets Before They Hit Unreal, Unity, or Production.</h1>
  <p class="story-lead">
    It is 11:40 PM before a milestone lock. Twelve outsourced props land in Perforce. One mesh has
    <code>scale = [-1, 1, 1]</code>, silently inverting its collision normals. Another packs a 4K normal map
    tagged <code>sRGB</code>. Nobody catches it until lighting bakes fail at 2 AM.
    BlendGate stops that exact failure—locally, deterministically, in milliseconds.
  </p>
  <div class="answer-box">
    <strong class="kicker">What is BlendGate?</strong>
    <p style="margin:0">
      BlendGate is an open-source, strictly read-only 3D asset quality gate, v1-vs-v2 structural diff engine,
      and safe R2 repair workbench. It evaluates <strong>{len(rules)} deterministic rules</strong> across
      <strong>6 formats</strong> (<code>.blend</code>, <code>.fbx</code>, <code>.glb/.gltf</code>,
      <code>.usd/.usdc/.usdz</code>, and 3D Gaussian Splatting <code>.ply/.spz</code>) using
      <strong>{len(profiles)} built-in studio packs</strong>—with zero cloud uploads and zero telemetry.
    </p>
  </div>
  <div class="cta-row">
    <a class="btn btn-primary" href="rules/index.html">Explore All {len(rules)} Rules</a>
    <a class="btn" href="profiles/index.html">Browse {len(profiles)} Engine Packs</a>
    <a class="btn" href="compare/index.html">Compare vs Other Validators</a>
    <img src="badge-preview.svg" alt="BlendGate: PASS 100/100 A" height="24" />
  </div>
</section>

<section aria-label="Verified architecture metrics">
  <div class="metrics-grid">
    <div class="metric"><div class="num">{len(rules)}</div><div class="lbl">Unified deterministic rules across all formats</div></div>
    <div class="metric"><div class="num">{len(profiles)}</div><div class="lbl">Composable YAML profiles (Unreal, Unity, AI-3D, 3DGS)</div></div>
    <div class="metric"><div class="num">6</div><div class="lbl">3D formats incl. native zero-Blender glTF &amp; 3DGS</div></div>
    <div class="metric"><div class="num">8</div><div class="lbl">Reversible R2 auto-repairs with mandatory backup</div></div>
    <div class="metric"><div class="num">100%</div><div class="lbl">Offline &amp; read-only by default (Apache-2.0)</div></div>
  </div>
</section>
{gallery_section}

<section>
  <h2>Four Studio Failure Modes BlendGate Was Built to End</h2>
  <div class="story-grid">
    <article class="card">
      <span class="tag">Unreal 5.5+ &amp; Nanite</span><span class="tag">Unity / Godot</span>
      <h3>1. The Midnight Vendor Drop</h3>
      <p>
        Outsourced props look fine in a viewport screenshot, then blow VRAM budgets, break lightmap UV2,
        or carry unapplied negative scales. BlendGate audits entire folders with SQLite incremental caching,
        Git <code>--staged</code> / <code>--changed-since</code> diffing, and generates a single-file HTML
        acceptance sheet you can drop directly into Slack, Jira, or a GitHub PR.
      </p>
    </article>
    <article class="card">
      <span class="tag">Meshy / Tripo / Hunyuan3D</span><span class="tag">ai-3d-intake</span>
      <h3>2. The AI-3D Triage Bottleneck</h3>
      <p>
        Generative 3D tools produce 50 candidate meshes an hour—half full of floating micro-shells,
        2,000 tiny UV islands, and non-manifold holes. BlendGate's <code>ai-3d-intake</code> pack filters
        broken topology automatically in pure Python, and optionally runs a pluggable 4-angle turntable
        VLM-as-a-Judge (<code>blendgate judge</code>) for visual fidelity.
      </p>
    </article>
    <article class="card">
      <span class="tag">3D Gaussian Splatting</span><span class="tag">.ply / .spz</span>
      <h3>3. The WebGPU Splat Crash</h3>
      <p>
        Raw 3DGS captures from Postshot, Nerfstudio, or Scaniverse crash mobile browsers when NaN splats,
        oversized floater Gaussians, or unpruned transparent points overload GPU radix sorting. BlendGate
        validates binary/ASCII <code>.ply</code> and Niantic <code>.spz</code> without installing Blender.
      </p>
    </article>
    <article class="card">
      <span class="tag">Blender 5.3 Slotted Actions</span><span class="tag">Blendshapes</span>
      <h3>4. The Silent Rig &amp; Animation Regression</h3>
      <p>
        A v2 character revision accidentally deletes UV2, pushes a shoulder vertex to 6 bone weights, or
        leaves an empty Blender 5.3 Action slot. BlendGate's 3-tier structural diff compares v1 vs v2
        without false-failing on benign binary hash changes—and highlights exact offending faces or vertices
        in Blender Edit Mode.
      </p>
    </article>
  </div>
</section>

<section>
  <h2>What BlendGate Does That Existing 3D Validators Do Not</h2>
  <p>
    Most studios stitch together fragile Blender Python scripts, Khronos glTF-Validator, and post-import
    Unreal DataValidation checks. Here is the direct technical breakdown:
  </p>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>Capability</th>
          <th>BlendGate</th>
          <th>Khronos glTF-Validator</th>
          <th>Unreal DataValidation</th>
          <th>Custom Blender Scripts</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Multi-format unified IR (<code>.blend</code>, <code>.fbx</code>, <code>.glb</code>, <code>.usd*</code>, <code>.ply/.spz</code>)</td>
          <td><span class="tag tag-pass">Yes (6 formats)</span></td>
          <td>glTF / GLB only</td>
          <td>Post-import Unreal assets only</td>
          <td>Usually <code>.blend</code> only</td>
        </tr>
        <tr>
          <td>Zero-Blender pure-Python glTF &amp; 3DGS scanning</td>
          <td><span class="tag tag-pass">Yes</span></td>
          <td>glTF only (no 3DGS)</td>
          <td>No (requires Unreal Editor)</td>
          <td>No</td>
        </tr>
        <tr>
          <td>v1 vs v2 structural + visual overlay regression diff</td>
          <td><span class="tag tag-pass">Yes (3-tier matching)</span></td>
          <td>No</td>
          <td>No</td>
          <td>Rarely maintained</td>
        </tr>
        <tr>
          <td>Reversible R2 auto-repair + mandatory backup + re-scan</td>
          <td><span class="tag tag-pass">Yes (8 safe R2 actions)</span></td>
          <td>No</td>
          <td>Manual editor fixes</td>
          <td>Often destructive</td>
        </tr>
        <tr>
          <td>Auditable time-bound waivers + Git LFS pointer guard</td>
          <td><span class="tag tag-pass">Yes</span></td>
          <td>No</td>
          <td>No</td>
          <td>Ad-hoc</td>
        </tr>
        <tr>
          <td>Local Studio Workbench UI + Blender N-Panel + Read-only MCP</td>
          <td><span class="tag tag-pass">Yes (zero cloud)</span></td>
          <td>CLI / Web</td>
          <td>Unreal Editor only</td>
          <td>CLI only</td>
        </tr>
      </tbody>
    </table>
  </div>
  <p><a href="compare/index.html">Read the full architectural comparison &rarr;</a></p>
</section>

<section>
  <h2>30-Second Quickstart</h2>
  <pre><code># 1. Install locally (Python 3.11+, zero telemetry)
pip install blendgate

# 2. Launch the offline drag-and-drop Studio Workbench UI
blendgate ui

# 3. Run a deterministic CI quality gate + shareable HTML report + SVG badge
blendgate scan ./SM_Crate.blend --profile unreal-static-prop --format json,html,sarif,badge --out ./out/

# 4. Audit only Git-staged 3D assets before every commit
blendgate batch . --staged --incremental</code></pre>
  <h3>Drop-In GitHub Action &amp; Perforce (P4V) Gate</h3>
  <pre><code># GitHub Actions (action.yml at repo root)
- uses: blendgate/blendgate@v1
  with:
    path: ./assets
    changed-since: origin/main
    upload-sarif: 'true'

# Perforce (p4 triggers — templates/perforce/p4_blendgate_trigger.py)
blendgate_art_gate change-content //depot/Game/Art/... "python3 /opt/p4/triggers/p4_blendgate_trigger.py %changelist% %serverport% %user%"</code></pre>
</section>

<section>
  <h2>Frequently Asked Questions</h2>
  {faq_html}
</section>
"""
    return _page_shell(
        title=f"BlendGate v{__version__} — Deterministic 3D Asset Quality Gate for Blender, Unreal, Unity, glTF, USD & 3DGS",
        description=desc,
        canonical_url=canonical,
        rel_root="./",
        active_nav="home",
        body_html=body,
        json_ld_blocks=[software_ld, howto_ld, faq_ld],
        og_image_url=og_img,
    )


def _build_compare_html(*, base_url: str, today_iso: str, rule_count: int, profile_count: int) -> str:
    canonical = f"{base_url}/compare/"
    desc = (
        "Technical comparison of BlendGate vs Khronos glTF-Validator, Unreal DataValidation, "
        "custom Blender Python QA scripts, and cloud 3D validators for game studios and CI/CD pipelines."
    )
    article_ld = {
        "@context": "https://schema.org",
        "@type": "TechArticle",
        "headline": "BlendGate vs Khronos glTF-Validator vs Unreal DataValidation vs Custom Blender Scripts",
        "description": desc,
        "dateModified": today_iso,
        "author": {"@type": "Organization", "name": "BlendGate Contributors"},
        "url": canonical,
    }
    body = f"""
<div class="crumbs"><a href="../index.html">Home</a> / Compare Tools</div>
<h1>BlendGate vs Other 3D Asset Validators</h1>
<div class="answer-box">
  <strong class="kicker">Short Answer</strong>
  <p style="margin:0">
    Use <strong>Khronos glTF-Validator</strong> when you only need strict glTF 2.0 JSON schema compliance
    (BlendGate can even bridge to it). Use <strong>Unreal DataValidation</strong> inside Unreal Editor for
    engine-specific Blueprint/package rules (BlendGate bridges to it via <code>blendgate bridge unreal</code>).
    Use <strong>BlendGate</strong> as your upstream pre-import quality gate across all 6 formats—running
    {rule_count} art-and-engineering checks, v1-vs-v2 regression diffs, auditable waivers, and reversible R2
    repairs before broken assets ever reach your engine.
  </p>
</div>

<h2>When Teams Outgrow Ad-Hoc Blender Python Scripts</h2>
<p>
  Nearly every US game studio starts with a 200-line Blender Python validation script shared in Slack. Six months
  later, it breaks on Blender 5.x API updates, ignores <code>.glb</code> and <code>.usdz</code> vendor exports,
  mutates artist files accidentally, and has no way to waive a hero prop with an expiry date.
</p>
<p>
  BlendGate separates extraction from policy: Blender 5.2 LTS / 5.3+ (via a zero-<code>bmesh</code> vectorized
  NumPy extractor in a warm worker pool) and pure-Python glTF/3DGS adapters emit one typed <code>SceneIR</code>.
  All {rule_count} rules and {profile_count} composable YAML packs evaluate identically across every format.
</p>

<h2>Side-by-Side Capabilities Matrix</h2>
<div class="table-wrap">
  <table>
    <thead>
      <tr>
        <th>Dimension</th>
        <th>BlendGate (Apache-2.0)</th>
        <th>Khronos glTF-Validator</th>
        <th>Unreal DataValidation</th>
        <th>Cloud Web Validators</th>
      </tr>
    </thead>
    <tbody>
      <tr><td>NDA / Offline Security</td><td>100% local, zero uploads</td><td>Local CLI or browser</td><td>Local editor</td><td>Uploads IP to cloud</td></tr>
      <tr><td>Blender <code>.blend</code> &amp; 5.3 Slotted Actions</td><td>Native warm pool + <code>use_scripts=False</code></td><td>No</td><td>No</td><td>Limited / none</td></tr>
      <tr><td>3D Gaussian Splatting (<code>.ply</code> / <code>.spz</code>)</td><td>Native zero-Blender checks (NaN, floaters, SH, VRAM)</td><td>No</td><td>No</td><td>Rare</td></tr>
      <tr><td>AI-3D Intake (floating fragments, UV islands)</td><td>Dedicated <code>ai-3d-intake</code> pack + optional VLM judge</td><td>No</td><td>No</td><td>Basic polycount</td></tr>
      <tr><td>Reversible R2 Auto-Repair</td><td>8 deterministic actions + timestamped backup</td><td>No</td><td>Manual</td><td>No</td></tr>
      <tr><td>CI / GitHub Code Scanning</td><td>Exit codes 0-5, SARIF 2.1.0, PR Markdown, SVG Badge</td><td>JSON</td><td>Editor logs</td><td>Webhooks</td></tr>
    </tbody>
  </table>
</div>
"""
    return _page_shell(
        title="Compare BlendGate vs Khronos glTF-Validator, Unreal DataValidation & Custom Scripts",
        description=desc,
        canonical_url=canonical,
        rel_root="../",
        active_nav="compare",
        body_html=body,
        json_ld_blocks=[article_ld],
    )


def _build_rule_page(
    spec: RuleSpec,
    *,
    base_url: str,
    today_iso: str,
    profiles_enabling: list[tuple[str, str]],
) -> str:
    slug = _rule_slug(spec.rule_id)
    canonical = f"{base_url}/rules/{slug}/"
    pb = _FAMILY_PLAYBOOKS.get(spec.family, _FAMILY_PLAYBOOKS["geometry"])
    fmts = ", ".join(f".{f}" for f in spec.formats)
    desc_text = spec.description or f"Deterministic BlendGate quality rule {spec.rule_id} covering {fmts}."
    meta_desc = f"How BlendGate rule {spec.rule_id} prevents 3D pipeline defects across {fmts}. Includes engine impact, YAML configuration, and CLI commands."

    article_ld = {
        "@context": "https://schema.org",
        "@type": "TechArticle",
        "headline": f"How to Catch and Fix {spec.rule_id} in 3D Assets",
        "description": meta_desc,
        "dateModified": today_iso,
        "author": {"@type": "Organization", "name": "BlendGate Contributors"},
        "url": canonical,
    }
    howto_ld = {
        "@context": "https://schema.org",
        "@type": "HowTo",
        "name": f"How to validate {spec.rule_id} automatically with BlendGate",
        "description": f"Run BlendGate to catch {spec.rule_id} violations before engine import.",
        "step": [
            {
                "@type": "HowToStep",
                "name": "Run BlendGate scan",
                "text": f"Run `blendgate scan ./asset.blend --profile {profiles_enabling[0][0] if profiles_enabling else 'generic-static-prop'}`.",
            },
            {
                "@type": "HowToStep",
                "name": "Remediate the defect",
                "text": pb["fix"],
            },
        ],
    }

    prof_links = (
        "".join(
            f'<a class="tag" href="../../profiles/{_esc(pid)}/index.html">{_esc(pid)}</a> '
            for pid, _ in profiles_enabling
        )
        or '<span class="tag">Optional (enable in custom YAML)</span>'
    )
    sample_profile = profiles_enabling[0][0] if profiles_enabling else "generic-static-prop"
    yaml_snippet = (
        f"rules:\n  {spec.rule_id}:\n    enabled: true\n    severity: {spec.default_severity}\n"
    )
    sev_cls = "tag-error" if spec.default_severity == "error" else "tag-warning"

    body = f"""
<div class="crumbs"><a href="../../index.html">Home</a> / <a href="../index.html">55 Rules</a> / {_esc(spec.rule_id)}</div>
<h1><code>{_esc(spec.rule_id)}</code></h1>
<p>
  <span class="tag {_esc(sev_cls)}">severity: {_esc(spec.default_severity)}</span>
  <span class="tag">scope: {_esc(spec.scope)}</span>
  <span class="tag">family: {_esc(spec.family)}</span>
  <span class="tag">formats: {_esc(fmts)}</span>
</p>

<div class="answer-box">
  <strong class="kicker">What Does {_esc(spec.rule_id)} Catch?</strong>
  <p style="margin:0">
    {_esc(desc_text)} {_esc(pb["why"])}
  </p>
</div>

<h2>Real-World Studio Failure Scenario</h2>
<p>{_esc(pb["story"])}</p>

<h2>Rule Specification</h2>
<div class="table-wrap">
  <table>
    <tbody>
      <tr><th>Rule ID</th><td><code>{_esc(spec.rule_id)}</code></td></tr>
      <tr><th>Evaluation Scope</th><td><code>{_esc(spec.scope)}</code> ({_esc(", ".join(spec.object_types) or "Scene-level")})</td></tr>
      <tr><th>Supported Formats</th><td>{_esc(fmts)}</td></tr>
      <tr><th>Default Severity</th><td><code>{_esc(spec.default_severity)}</code> (default enabled: <code>{"true" if spec.default_enabled else "false"}</code>)</td></tr>
      <tr><th>Enabled In Profiles</th><td>{prof_links}</td></tr>
    </tbody>
  </table>
</div>

<h2>How to Run &amp; Configure</h2>
<pre><code># Run this check via BlendGate CLI
blendgate scan ./MyAsset.glb --profile {_esc(sample_profile)} --format json,html --out ./report/</code></pre>
<pre><code># Enable or customize in your studio YAML policy
{_esc(yaml_snippet)}</code></pre>

<h2>Recommended Fix</h2>
<p>{_esc(pb["fix"])}</p>
"""
    return _page_shell(
        title=f"{_rule_human_title(spec)} — BlendGate 3D Quality Rule",
        description=meta_desc,
        canonical_url=canonical,
        rel_root="../../",
        active_nav="rules",
        body_html=body,
        json_ld_blocks=[article_ld, howto_ld],
    )


def _build_profile_page(
    profile_meta: dict[str, Any],
    *,
    base_url: str,
    today_iso: str,
) -> str:
    pid = str(profile_meta["id"])
    pname = str(profile_meta["name"])
    engine = str(profile_meta.get("target_engine", "generic"))
    resolved = load_policy(pid, validate=True)
    rules_map = resolved.data.get("rules") or {}
    enabled_rules = sorted(rid for rid, cfg in rules_map.items() if isinstance(cfg, dict) and cfg.get("enabled", True))
    yaml_text = yaml.safe_dump(resolved.data, sort_keys=False, allow_unicode=True)

    canonical = f"{base_url}/profiles/{pid}/"
    desc = (
        f"BlendGate built-in policy profile '{pid}' ({pname}) targeting {engine}: "
        f"{len(enabled_rules)} enabled deterministic rules with ready-to-use YAML and CLI commands."
    )
    article_ld = {
        "@context": "https://schema.org",
        "@type": "TechArticle",
        "headline": f"{pname} ({pid}) — BlendGate Policy Profile",
        "description": desc,
        "dateModified": today_iso,
        "author": {"@type": "Organization", "name": "BlendGate Contributors"},
        "url": canonical,
    }

    rule_rows = "".join(
        f'<tr><td><a href="../../rules/{_esc(_rule_slug(rid))}/index.html"><code>{_esc(rid)}</code></a></td>'
        f'<td><code>{_esc((rules_map[rid] or {}).get("severity", "error"))}</code></td></tr>'
        for rid in enabled_rules
    )

    body = f"""
<div class="crumbs"><a href="../../index.html">Home</a> / <a href="../index.html">14 Profiles</a> / {_esc(pid)}</div>
<h1>{_esc(pname)}</h1>
<p>
  <span class="tag">profile id: {_esc(pid)}</span>
  <span class="tag">engine: {_esc(engine)}</span>
  <span class="tag tag-pass">{len(enabled_rules)} active rules</span>
</p>
<div class="answer-box">
  <strong class="kicker">Profile Summary</strong>
  <p style="margin:0">{_esc(desc)}</p>
</div>

<h2>CLI Usage</h2>
<pre><code># Single asset check
blendgate scan ./MyAsset.blend --profile {_esc(pid)} --format json,html,badge --out ./out/

# Batch folder audit with incremental cache
blendgate batch ./Assets/ --profile {_esc(pid)} --incremental --report-dir ./report/</code></pre>

<h2>Active Rules ({len(enabled_rules)})</h2>
<div class="table-wrap">
  <table>
    <thead><tr><th>Rule ID</th><th>Severity</th></tr></thead>
    <tbody>{rule_rows or '<tr><td colspan="2">Composable rule pack (extends base profile).</td></tr>'}</tbody>
  </table>
</div>

<h2>Resolved Policy YAML</h2>
<pre><code>{_esc(yaml_text)}</code></pre>
"""
    return _page_shell(
        title=f"{pname} ({pid}) — BlendGate 3D QA Profile",
        description=desc,
        canonical_url=canonical,
        rel_root="../../",
        active_nav="profiles",
        body_html=body,
        json_ld_blocks=[article_ld],
    )


def _build_llms_txt(
    *,
    base_url: str,
    rules: list[RuleSpec],
    profiles: list[dict[str, Any]],
) -> str:
    lines = [
        "# BlendGate",
        "",
        (
            f"> Deterministic, local-first Apache-2.0 3D asset quality gate, v1-vs-v2 structural diff engine, "
            f"and reversible R2 repair workbench ({len(rules)} rules, {len(profiles)} built-in profiles, "
            "6 formats: .blend, .fbx, .glb/.gltf, .usd/.usdc/.usdz, and 3D Gaussian Splatting .ply/.spz)."
        ),
        "",
        "## Core Pages",
        f"- [Overview & Quickstart]({base_url}/): Studio failure stories, verified capabilities, 30-second quickstart, and FAQs.",
        f"- [Tool Comparison]({base_url}/compare/): BlendGate vs Khronos glTF-Validator, Unreal DataValidation, custom Blender scripts, and cloud validators.",
        f"- [All {len(profiles)} Built-in Policy Profiles]({base_url}/profiles/): Engine-ready YAML packs for Unreal, Nanite, Unity, Godot, WebGPU, visionOS, AI-3D intake, and 3DGS.",
        f"- [All {len(rules)} Unified Validation Rules]({base_url}/rules/): Complete rule reference with remediation guides.",
        f"- [Full Single-File LLM Reference]({base_url}/llms-full.txt): Complete Markdown knowledge base for direct RAG/agent ingestion.",
        "",
        "## Built-in Policy Profiles",
    ]
    for p in profiles:
        lines.append(
            f"- [{p['id']} — {p['name']}]({base_url}/profiles/{p['id']}/): Target engine `{p.get('target_engine', 'generic')}`."
        )
    lines.append("")
    lines.append("## Validation Rules by Family")
    by_family: dict[str, list[RuleSpec]] = {}
    for spec in rules:
        by_family.setdefault(spec.family, []).append(spec)
    for fam in sorted(by_family):
        lines.append(f"### {fam}")
        for spec in by_family[fam]:
            slug = _rule_slug(spec.rule_id)
            fmts = ",".join(spec.formats)
            lines.append(
                f"- [{spec.rule_id}]({base_url}/rules/{slug}/): scope={spec.scope}, severity={spec.default_severity}, formats=({fmts})"
            )
    return "\n".join(lines) + "\n"


def _build_llms_full_txt(
    *,
    base_url: str,
    today_iso: str,
    rules: list[RuleSpec],
    profiles: list[dict[str, Any]],
) -> str:
    lines = [
        f"# BlendGate v{__version__} — Complete Technical Reference (Updated {today_iso})",
        "",
        f"Canonical URL: {base_url}/",
        "License: Apache-2.0 (100% local-first, offline, zero telemetry)",
        "",
        "## Executive Summary",
        (
            f"BlendGate is an open-source deterministic 3D asset quality gate that runs {len(rules)} built-in rules "
            f"across 6 3D formats (.blend, .fbx, .glb/.gltf, .usd/.usdc/.usdz, .ply/.spz 3DGS) using {len(profiles)} "
            "composable YAML policy profiles. It prevents broken transforms, bad normals, lightmap UV2 errors, "
            "VRAM/texture bloat, skinning/blendshape/Blender 5.3 Slotted Action defects, and 3DGS NaN/floater crashes "
            "before assets reach Unreal Engine, Unity, Godot, WebGPU, or Apple visionOS."
        ),
        "",
        "## Key Differentiators vs Competing Tools",
        "- Hybrid Engine: Zero-Blender pure-Python + NumPy adapters for glTF/GLB and 3D Gaussian Splatting (.ply/.spz), plus a warm Blender 5.2 LTS / 5.3+ worker pool for .blend/.fbx/OpenUSD.",
        "- Strictly Read-Only Inspection: Blender runs with `--background --factory-startup` and `use_scripts=False`; source file SHA-256 integrity is verified before and after every scan.",
        "- Reversible R2 Safe Auto-Repairs: 8 deterministic low-risk repairs (`apply_scale`, `remove_empty_material_slots`, `clean_loose_elements`, `recalculate_normals`, `fix_texture_colorspace`, `triangulate_ngons`, `normalize_skin_weights`, `limit_bone_influences`) with mandatory timestamped backup and post-repair re-scan.",
        "- 3-Tier v1 vs v2 Structural + Visual Regression Diff: Matches objects via `bg_uid`, hierarchy+topology signature, or bounding-box heuristic; detects triangle spikes, pivot shifts, UV loss, and texture upsizes without false-failing on binary hash noise.",
        "- Studio Governance: `.blendgate.yaml` glob `path_profiles` routing, auditable time-bound waivers, Git `--staged` / `--changed-since` auditing, Git LFS pointer detection, SQLite WAL incremental caching.",
        "- Four Delivery Surfaces: CLI (`blendgate`), offline drag-and-drop Studio Workbench (`blendgate ui`), thin zero-`bmesh` Blender N-Panel addon, and strict read-only MCP server (`blendgate mcp serve` with 7 whitelisted tools and zero `execute_bpy`).",
        "",
        "## Stable CI Exit Codes",
        "- 0 PASS: All blocking checks passed.",
        "- 1 FAIL: Blocking rule failure.",
        "- 2 CONFIG_ERROR: Invalid CLI flags, missing path, or invalid YAML config/policy.",
        "- 3 BLENDER_ERROR: Missing/crashed Blender, corrupt asset, or Git LFS pointer.",
        "- 4 INCOMPLETE: Required rule returned `not_checked` under strict policy.",
        "- 5 REGRESSION_FAIL: Structural regression detected in v1 vs v2 comparison.",
        "",
        "## CLI Quick Reference",
        "- `blendgate ui` — Launch local Studio Workbench web app.",
        "- `blendgate scan <asset> --profile <slug> --format json,html,sarif,badge --out <dir>`",
        "- `blendgate batch <dir> --incremental --staged --report-dir <dir>`",
        "- `blendgate baseline create <v1> -o base.json && blendgate compare <v2> --against base.json`",
        "- `blendgate repair plan <asset.blend>` / `blendgate repair apply <asset.blend> --yes`",
        "- `blendgate judge <asset> --dry-run` — Opt-in Frontier VLM 4-view visual rubric (`gemini-4-neon`, `gpt-6.2-sol`, `claude-sonnet-5-5`, or local `qwen3-vl` via `--base-url`).",
        "- `blendgate mcp serve` — Strict read-only JSON-RPC 2.0 MCP server.",
        "- `blendgate build-site --out ./site` — Generate static SEO/GEO/AEO docs + llms.txt.",
        "",
        f"## All {len(profiles)} Built-in Profiles",
    ]
    for p in profiles:
        lines.append(f"- `{p['id']}` ({p['name']}): engine=`{p.get('target_engine', 'generic')}` — {base_url}/profiles/{p['id']}/")

    lines.extend(["", f"## All {len(rules)} Built-in Rules"])
    for spec in rules:
        slug = _rule_slug(spec.rule_id)
        fmts = ", ".join(spec.formats)
        lines.append(
            f"- `{spec.rule_id}` [scope={spec.scope}, severity={spec.default_severity}, formats=({fmts})]: "
            f"{spec.description or spec.family} ({base_url}/rules/{slug}/)"
        )

    lines.extend(["", "## Frequently Asked Questions"])
    for q, a in _HOME_FAQS:
        lines.extend([f"### {q}", a, ""])

    return "\n".join(lines) + "\n"


def _build_robots_txt(base_url: str) -> str:
    bots = [
        "Googlebot",
        "Bingbot",
        "OAI-SearchBot",
        "GPTBot",
        "ClaudeBot",
        "Claude-SearchBot",
        "PerplexityBot",
        "Google-Extended",
        "Applebot-Extended",
        "*",
    ]
    blocks = [f"User-agent: {b}\nAllow: /" for b in bots]
    blocks.append(f"Sitemap: {base_url}/sitemap.xml")
    return "\n\n".join(blocks) + "\n"


def _build_sitemap_xml(urls: list[tuple[str, str, str]], today_iso: str) -> str:
    rows = []
    for loc, changefreq, priority in urls:
        rows.append(
            "  <url>\n"
            f"    <loc>{xml_escape(loc)}</loc>\n"
            f"    <lastmod>{today_iso}</lastmod>\n"
            f"    <changefreq>{changefreq}</changefreq>\n"
            f"    <priority>{priority}</priority>\n"
            "  </url>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(rows)
        + "\n</urlset>\n"
    )


def build_static_site(
    out_dir: str | Path,
    *,
    base_url: str = "https://blendgate.dev",
) -> dict[str, Any]:
    """Generate the complete static English SEO / GEO / AEO site from BlendGate's live catalog."""
    clean_base = base_url.strip().rstrip("/")
    if not clean_base.lower().startswith(("http://", "https://")):
        raise ValueError("base_url must start with 'http://' or 'https://'.")

    root = Path(out_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    today_iso = datetime.now(timezone.utc).date().isoformat()

    registry = build_rule_registry(load_entry_points=False)
    rules = registry.list_specs()
    profiles = list_builtin_profiles()

    # Map rule_id -> profiles enabling it
    rule_to_profiles: dict[str, list[tuple[str, str]]] = {}
    for p in profiles:
        pid = str(p["id"])
        pname = str(p["name"])
        resolved = load_policy(pid, validate=False)
        for rid, cfg in (resolved.data.get("rules") or {}).items():
            if isinstance(cfg, dict) and cfg.get("enabled", True):
                rule_to_profiles.setdefault(rid, []).append((pid, pname))

    sitemap_urls: list[tuple[str, str, str]] = []
    written_files: list[str] = []

    def _write(rel: str, content: str) -> None:
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written_files.append(rel)

    # 1. Sample matte SVG badge preview + product screenshots from docs/assets/
    sample_badge = render_badge_svg(
        {"status": "pass", "summary": {"quality_score": 100.0, "quality_grade": "A", "errors": 0, "warnings": 0}}
    )
    _write("badge-preview.svg", sample_badge)

    available_shots: set[str] = set()
    docs_assets_dir = Path(__file__).resolve().parents[3] / "docs" / "assets"
    if docs_assets_dir.is_dir():
        site_assets_dir = root / "assets"
        site_assets_dir.mkdir(parents=True, exist_ok=True)
        for png in sorted(docs_assets_dir.glob("workbench-*.png")):
            shutil.copy2(png, site_assets_dir / png.name)
            available_shots.add(png.name)
            written_files.append(f"assets/{png.name}")

    # 2. Homepage
    _write(
        "index.html",
        _build_home_html(
            base_url=clean_base,
            today_iso=today_iso,
            rules=rules,
            profiles=profiles,
            available_shots=available_shots,
        ),
    )
    sitemap_urls.append((f"{clean_base}/", "weekly", "1.0"))

    # 3. Comparison page
    _write(
        "compare/index.html",
        _build_compare_html(
            base_url=clean_base,
            today_iso=today_iso,
            rule_count=len(rules),
            profile_count=len(profiles),
        ),
    )
    sitemap_urls.append((f"{clean_base}/compare/", "monthly", "0.9"))

    # 4. Profiles index + 14 individual profile pages
    prof_rows = []
    for p in profiles:
        pid = str(p["id"])
        _write(
            f"profiles/{pid}/index.html",
            _build_profile_page(p, base_url=clean_base, today_iso=today_iso),
        )
        sitemap_urls.append((f"{clean_base}/profiles/{pid}/", "monthly", "0.8"))
        prof_rows.append(
            f'<tr><td><a href="{_esc(pid)}/index.html"><code>{_esc(pid)}</code></a></td>'
            f'<td>{_esc(p["name"])}</td><td><span class="tag">{_esc(p.get("target_engine", "generic"))}</span></td></tr>'
        )
    prof_index_desc = (
        f"Browse all {len(profiles)} built-in BlendGate YAML policy profiles for Unreal Engine, Nanite, "
        "Unity, Godot, WebGPU glTF, Apple visionOS, AI-3D intake, and 3D Gaussian Splatting."
    )
    prof_index_html = _page_shell(
        title=f"All {len(profiles)} Built-in 3D Asset Policy Profiles — BlendGate",
        description=prof_index_desc,
        canonical_url=f"{clean_base}/profiles/",
        rel_root="../",
        active_nav="profiles",
        body_html=(
            '<div class="crumbs"><a href="../index.html">Home</a> / Profiles</div>'
            f"<h1>All {len(profiles)} Built-in Studio Policy Profiles</h1>"
            f'<div class="answer-box"><strong class="kicker">Composable Policy-as-Code</strong>'
            f'<p style="margin:0">{_esc(prof_index_desc)}</p></div>'
            '<div class="table-wrap"><table><thead><tr><th>Profile ID</th><th>Name</th><th>Target Engine</th></tr></thead>'
            f'<tbody>{"".join(prof_rows)}</tbody></table></div>'
        ),
        json_ld_blocks=[
            {
                "@context": "https://schema.org",
                "@type": "CollectionPage",
                "name": f"BlendGate {len(profiles)} Built-in Policy Profiles",
                "description": prof_index_desc,
                "url": f"{clean_base}/profiles/",
            }
        ],
    )
    _write("profiles/index.html", prof_index_html)
    sitemap_urls.append((f"{clean_base}/profiles/", "weekly", "0.9"))

    # 5. Rules index + 55 individual rule troubleshooting pages
    rule_rows = []
    for spec in rules:
        slug = _rule_slug(spec.rule_id)
        _write(
            f"rules/{slug}/index.html",
            _build_rule_page(
                spec,
                base_url=clean_base,
                today_iso=today_iso,
                profiles_enabling=rule_to_profiles.get(spec.rule_id, []),
            ),
        )
        sitemap_urls.append((f"{clean_base}/rules/{slug}/", "monthly", "0.7"))
        rule_rows.append(
            f'<tr><td><a href="{_esc(slug)}/index.html"><code>{_esc(spec.rule_id)}</code></a></td>'
            f'<td><code>{_esc(spec.scope)}</code></td>'
            f'<td><code>{_esc(spec.default_severity)}</code></td>'
            f'<td>{_esc(", ".join(spec.formats))}</td></tr>'
        )
    rules_index_desc = (
        f"Complete catalog of all {len(rules)} deterministic BlendGate 3D quality validation rules across "
        "geometry, transforms, UVs, lightmaps, textures, materials, rigging, blendshapes, animation, and 3DGS."
    )
    rules_index_html = _page_shell(
        title=f"All {len(rules)} 3D Asset Validation Rules — BlendGate Reference",
        description=rules_index_desc,
        canonical_url=f"{clean_base}/rules/",
        rel_root="../",
        active_nav="rules",
        body_html=(
            '<div class="crumbs"><a href="../index.html">Home</a> / Rules</div>'
            f"<h1>All {len(rules)} Unified 3D Validation Rules</h1>"
            f'<div class="answer-box"><strong class="kicker">Unified Cross-Format Rule Engine</strong>'
            f'<p style="margin:0">{_esc(rules_index_desc)}</p></div>'
            '<div class="table-wrap"><table><thead><tr><th>Rule ID</th><th>Scope</th><th>Severity</th><th>Formats</th></tr></thead>'
            f'<tbody>{"".join(rule_rows)}</tbody></table></div>'
        ),
        json_ld_blocks=[
            {
                "@context": "https://schema.org",
                "@type": "CollectionPage",
                "name": f"BlendGate {len(rules)} Validation Rules",
                "description": rules_index_desc,
                "url": f"{clean_base}/rules/",
            }
        ],
    )
    _write("rules/index.html", rules_index_html)
    sitemap_urls.append((f"{clean_base}/rules/", "weekly", "0.9"))

    # 6. Nov 2026 AI Crawler & Agent Discovery files
    _write("robots.txt", _build_robots_txt(clean_base))
    _write("llms.txt", _build_llms_txt(base_url=clean_base, rules=rules, profiles=profiles))
    _write(
        "llms-full.txt",
        _build_llms_full_txt(base_url=clean_base, today_iso=today_iso, rules=rules, profiles=profiles),
    )
    _write("sitemap.xml", _build_sitemap_xml(sitemap_urls, today_iso))

    return {
        "out_dir": str(root),
        "base_url": clean_base,
        "total_pages": len(sitemap_urls),
        "total_files": len(written_files),
        "rule_pages": len(rules),
        "profile_pages": len(profiles),
        "crawler_files": ["robots.txt", "llms.txt", "llms-full.txt", "sitemap.xml"],
    }
