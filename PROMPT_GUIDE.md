# Nano Banana → TripoSG Image-to-3D Prompt Guide

A universal prompting specification for generating **multi-view orthographic reference images & normal maps** (e.g., in Gemini / Nano Banana) that reconstruct cleanly in **TripoSG Studio** — giving you watertight 3D geometry **and** sharp UV atlas projection with minimal cleanup.

---

## The 7 Universal Rules

Every rule below maps directly to a concrete failure mode in single-image 3D reconstruction (`TripoSG`) and automated backdrop cutout + planar UV texture baking (`TripoSG Studio`):

| # | Rule | Why It Matters |
|---|------|----------------|
| **1** | **Pure orthographic camera** (`0°` pitch, `0°` yaw, zero perspective tilt) | Perspective distortion makes feet drift apart, heads inflate, and front/back/side silhouettes fail to line up on the UV plane. |
| **2** | **Pure solid flat `#FFFFFF` background (or `#FF00FF` / `#00FF00` / `#808080` for hollow props), zero cast shadow** | TripoSG Studio auto-detects the 4-corner backdrop color and strips both the outer background and flat interior holes (wheel spokes, canopy arches, cages) while preserving shaded bright highlights. For hollow props that also contain bright white materials, a flat chroma-key (`#FF00FF` / `#00FF00`) or neutral `#808080` backdrop makes interior holes 100% unambiguous. Floor shadows become phantom blobs. |
| **3** | **Flat, even diffuse "albedo-first" lighting** | No dramatic side-lighting, rim light, bloom, glow, fog, or vignette. Any strong cast shadow gets baked permanently into the 3D texture, fighting your game engine's real-time lighting. Shade crevices only with subtle hand-painted ambient occlusion / grime. |
| **4** | **Symmetrical A-pose with clear silhouette gaps** | Arms angled out ~`30°` away from the torso, feet shoulder-width apart and flat on one horizontal ground line. Touching arms/cloaks fuse into the torso during marching cubes reconstruction. |
| **5** | **Chunky, solid, connected low-poly forms** | Avoid floating particles, magic orbs, sparks, smoke, paper-thin ribbons, delicate chains, feathers, and wire-thin splayed fingers. Keep weapons, staves, shields, and lanterns **separate** as standalone prop generations so they don't fuse into the character mesh. |
| **6** | **Full subject centered with `10–15%` clean margin** | Never crop hats, boots, fingertips, cuffs, or robe hems. All views need breathing room on all four sides so bounding-box projections align cleanly. |
| **7** | **Strict multi-view alignment (same chat session)** | Always generate `Back`, `Left`, `Right`, `Top`, and `Normal` maps as follow-up turns referencing Turn 1. Keep identical height/landmark alignment and **explicitly mirror left/right asymmetric details** from the viewer's perspective. |

---

## Copy-Paste Templates

### 1. Character — Front View (Turn 1)

```text
Orthographic front-view character turnaround sheet render of a single [SUBJECT], full body, dead-center straight-on camera at waist height, 0-degree pitch and 0-degree yaw, zero perspective distortion.

Background & Framing: Pure solid flat #FFFFFF white background, completely empty, zero floor plane, zero ground shadow, zero vignette, zero text or labels. Leave a clean 12% pure white margin on all four sides with the entire character uncropped from tip of headgear to soles of boots.

Pose & Silhouette: Neutral symmetrical A-pose standing straight, facing directly toward the camera. Arms held slightly out at ~30 degrees from the torso with clear white gap under both armpits and between both legs. Feet planted flat shoulder-width apart on a single level horizontal line. Compact gloved or mitten-like sturdy hands (no delicate splayed wire-thin fingers).

Geometry-Friendly Forms: Chunky, solid, connected silhouette designed for low-poly 3D image-to-3D reconstruction. [OUTFIT/ARMOR DESCRIPTION]. Keep hands empty — no staff, weapon, shield, floating magic orb, sparks, smoke, ribbons, dangling chains, or transparent cloth.

Lighting & Style: [STYLE/PALETTE]. Flat, even, diffuse albedo-first lighting from all directions with no dramatic directional shadows, no rim glow, no bloom, no emissive glare. Subtle hand-painted crease darkening and surface grime baked directly into the colors for crisp readability.
```

### 2. Character — Matched Back View (Turn 2, same chat)

> Attach or directly reference the Turn 1 image in the same conversation so proportions and colors stay locked.

```text
Using the exact same character, proportions, color palette, art style, and scale from the previous front-view image, generate the exact matching orthographic BACK view (rotated precisely 180 degrees around the vertical axis, facing directly away from the camera).

Strict Alignment: Identical dead-center framing, 0-degree pitch and 0-degree yaw, pure solid flat #FFFFFF white background, zero floor, zero cast shadow, identical 12% white margins, and exact same vertical heights for the top of the head/hat, shoulders, elbows, hands, belt, robe hem, and soles of boots. Same symmetrical A-pose with identical ~30-degree arm gaps and stance width.

Mirrored Back Details: Show the back of the head/hat/hood, back of the cloak/robe, back of the shoulders, belt, heels of boots, and back of the hands. Accurately mirror any asymmetric accessories from the viewer's perspective: [MIRRORED ASYMMETRY — e.g., the hip pouch that was on the viewer's left in the front view MUST now be on the viewer's right; the strap running top-left to bottom-right on the front MUST now run top-right to bottom-left on the back].

Lighting & Cleanliness: Identical flat, even diffuse albedo-first lighting, no cast shadows, no rim glow, no floating particles, no extra props, no text or labels.
```

### 3. Hands — FPS First-Person Left / Right

> Use the **`Hand`** Asset Type preset in TripoSG Studio (auto-selects `Longest Axis`, `Wrist / Cuff` pivot, `hand_right` / `hand_left` 19-bone rig with vertical `GripSocket`, and FPS grip animations). Generate **one** hand cleanly, then either generate the matched back view or use **`Mirror L ↔ R`** in the Studio to create the opposite hand automatically.

**Palm / Dorsal Front View (Turn 1):**
```text
Orthographic flat top-down render of a single isolated [RIGHT / LEFT] forearm and hand wearing [GLOVE/BRACER STYLE, e.g., worn stitched leather fingerless glove with iron-buckled bracer], oriented horizontally from the wrist cuff on the RIGHT edge toward the fingertips pointing LEFT (or consistently left-to-right), centered with a 14% margin on all four sides.

Pose & Separation: Neutral open hand, fingers straight and slightly separated with clear solid background gaps between index, middle, ring, and pinky fingers so every finger isolates cleanly for auto-rigging. Thumb angled outward ~35–45 degrees clearly separated from the index finger.

Background & Framing: Pure solid flat #FFFFFF white background, completely empty, zero cast shadow, zero ambient glow, zero text or labels. Full uncropped silhouette from forearm cuff end to longest fingertip.

Lighting & Style: [STYLE/PALETTE]. Flat, even diffuse albedo-first lighting with subtle crease shading around knuckles, leather stitching, and straps only. No dramatic highlights or dark drop shadows.
```

**Matched Opposite Side (Turn 2, same chat):**
```text
Using the exact same [RIGHT / LEFT] gloved forearm and hand from the previous image, flip it precisely 180 degrees along its horizontal forearm-to-fingertip axis to show the EXACT matching opposite surface ([BACK OF HAND / PALM]).

Strict Alignment: Identical horizontal orientation, exact same cuff position, exact same finger lengths, exact same spacing and thumb angle, identical 14% margin on all four sides, pure solid flat #FFFFFF white background, zero cast shadow, zero text or labels.

Details: Show matched leather seams, knuckles/nails (on dorsal side) OR padded palm creases and grip patches (on palm side). Identical flat even diffuse albedo-first lighting.
```

### 4. Head / Bust (for `head_bust` 5-bone rig + `Talk` / `Nod` / `Look_Around`)

> Use the **`Head`** Asset Type preset in TripoSG Studio (`head_bust` rig: `Neck`, `Head`, `Jaw`, `LeftEye`, `RightEye`).

```text
Orthographic straight-on front view of a single sculpted [SUBJECT] head and neck bust ending cleanly at the base of the neck / collar, dead-center camera at eye level, 0-degree pitch and 0-degree yaw, zero perspective distortion.

Background & Framing: Pure solid flat #FFFFFF white background, zero floor plane, zero cast shadow, zero vignette, zero text. Leave a clean 14% margin on all four sides with ears, headgear/hair, and neck base completely uncropped.

Expression & Anatomy: Neutral symmetrical expression, mouth gently closed along a clear horizontal line, eyes looking straight ahead at the camera, sturdy well-defined jawline and chin separated cleanly from the neck for accurate Jaw/Eye bone placement.

Lighting & Style: [STYLE/PALETTE]. Flat, even diffuse albedo-first lighting with subtle crease occlusion around eyelids, nostrils, lips, and ears. No dramatic shadows, no rim glow.
```

### 5. Standalone Prop / Weapon / Item

```text
Orthographic straight-on front view of a single [PROP NAME], centered upright with a 15% margin on all four sides. Pure solid flat #FFFFFF white background, zero floor plane, zero cast shadow, zero glow, zero smoke, zero floating particles, zero hands holding it, zero text. Chunky, thick, solid silhouette built for low-poly 3D image-to-3D reconstruction (avoid paper-thin blades or hair-thin rings). [STYLE/PALETTE]. Flat, even diffuse albedo-first lighting with subtle hand-painted wear and crevice darkening only.
```

### 6. 4-View + TOP Hollow Props on Chroma-Key (`#FF00FF` / `#00FF00` / `#808080`)

> Best for **carts, spoked wheels, arches, fences, cages, crates, lanterns, bridges, and vehicles** — especially when the object contains pale/white cloth, bone, or snow next to interior openings. TripoSG Studio auto-detects the 4-corner chroma-key color and strips **every** interior opening cleanly before edge bleeding. Adding the optional **`TOP`** view switches the atlas to **`2×3` (F/B, L/R, TOP/BOTTOM)** so roofs and interiors never stretch side pixels!

**Replace `[BG_COLOR]` with one of:** `#FF00FF` (magenta — best for wood/foliage/blue objects), `#00FF00` (green — best for purple/red/pink objects), or `#808080` (neutral gray — best when avoiding chroma spill on delicate textures).

**Turn 1 — FRONT View:**
```text
Orthographic straight-on FRONT view of a single [HOLLOW PROP, e.g., covered medieval wooden merchant cart with spoked iron-rimmed wheels and crates inside], centered with a 12% margin on all four sides, 0-degree pitch, 0-degree yaw, zero perspective distortion.

Background: Pure solid flat [BG_COLOR] background with ZERO gradients, ZERO floor plane, ZERO ground shadow, and ZERO bounce tint onto the object. Every interior gap (between wheel spokes, under canopy arches, between railing bars, inside cage openings) MUST show pure clean flat [BG_COLOR].

Style & Lighting: [STYLE/PALETTE]. Flat, even diffuse albedo-first lighting, chunky game-ready silhouette, crisp dark outlines/edges against [BG_COLOR], zero text or watermarks.
```

**Turn 2 — BACK View (same chat):**
```text
Using the exact same [HOLLOW PROP] from Turn 1, generate the exact matching orthographic BACK view (rotated precisely 180 degrees around the vertical axis). Keep identical proportions, vertical heights, 12% margin, pure solid flat [BG_COLOR] background filling all exterior and interior openings, zero cast shadow, and flat even diffuse albedo-first lighting.
```

**Turn 3 — LEFT & RIGHT Side Views (same chat):**
```text
Using the exact same [HOLLOW PROP] from Turn 1, generate the exact matching orthographic LEFT side profile (rotated exactly 90 degrees). Keep identical vertical height, roofline, wheel radius, axle height, and 12% margin. Every spoke gap and interior opening MUST be pure flat [BG_COLOR]. Zero shadow, zero perspective tilt, zero text.
```
*(Repeat once with `RIGHT side profile (-90 degrees)` if asymmetric, or omit `RIGHT` to auto-mirror `LEFT`.)*

**Turn 4 — TOP View (optional, for the `TOP` 2×3 atlas slot):**
```text
Using the exact same [HOLLOW PROP] from Turn 1, generate the exact matching orthographic TOP-DOWN view looking straight down (-90 degree pitch), with the front of the object pointing DOWN toward the bottom of the frame. Pure solid flat [BG_COLOR] background, zero cast shadow, 12% margin on all four sides, flat even diffuse albedo-first lighting, no perspective distortion.
```

### 7. Tangent-Space Normal Map Generation (Front & Back, OpenGL Y+)

> Drop the outputs into **`NORMAL F`** and **`NORMAL B`** in TripoSG Studio (keep `Normal Mode: Project`). TripoSG Studio automatically strips corner watermarks and renormalizes flat backgrounds to `(128, 128, 255)`.

```text
Convert the EXACT silhouette and surface details of the attached [FRONT / BACK] reference image into a clean OpenGL (Y-up, green channel = UP) tangent-space normal map.

Strict Alignment: Pixel-for-pixel identical framing, pose, scale, and margins to the attached image — DO NOT rotate, crop, zoom, or alter the silhouette.

Color Rules: Background MUST be completely flat uniform #8080FF (RGB 128, 128, 255). Left-facing bevels tint cyan/blue-green, right-facing bevels tint pink/magenta, upward-facing bevels tint bright light-green, downward-facing bevels tint purple/blue. Encode crisp relief for armor seams, wood grain planks, rivets, fabric folds, leather stitching, and panel bevels. Zero shadows, zero lighting, zero text, zero watermarks.
```

---

## Quick Troubleshooting

| Symptom in TripoSG Studio | Root Cause | Fix |
|---------------------------|------------|-----|
| White halo or eaten edges around the model | Off-white `#F2F2F2` background, floor shadow, or soft glow | Adjust **Edge Erosion (`0–3 px`)**, check **Mask Preview**, or re-prompt with *"pure solid flat `#FFFFFF` background, zero cast shadow"* |
| White patches inside wheel spokes, arches, or gaps | Hollow interior gap filled with flat background color (or white cloth next to white BG) | Verify **Remove Interior Holes** is ON in **Mask Preview**; for hollow props with white paint/cloth, re-generate on `#FF00FF`, `#00FF00`, or `#808080` |
| Stretched roof or interior crate pixels on hollow props | Only F/B/L/R views supplied | Drop a matching top-down render into the **`TOP`** slot (auto-switches to `2×3` atlas) and try `Hole / Edge Fill: Inpaint (Telea)` |
| Shiny wood/cloth or flat dull iron rivets with Auto PBR | Lighting contrast baked too strong in albedo | Check `Roughness` & `Metallic` channels via the viewport **`PBR` dropdown**; keep source lighting flat & diffuse so desaturated metal reads cleanly |
| Arms or cloak fused into the torso | Narrow stance or hanging sleeves touching the hips | Increase pose separation: *"30–35 degree A-pose, clear white space between arms, sleeves, and torso"* |
| Adjacent fingers fused during hand animation | Fingers touching in source image | Re-prompt hand view with explicit gaps between all 4 fingers + thumb angled `35–45°` outward; inspect **Weights** heatmap in **Rig Guide** |
| Back texture seams / belt doesn't match side-to-side | Turn 2 wasn't mirrored from viewer's left/right, or camera pitched | Explicitly list mirrored viewer-side positions in Turn 2 and keep identical vertical landmark heights |
| Only have a front image? | Optional back/side/top slots left empty | Works fine front-only (mirrors front atlas), though matched Back/Left/Right/Top views sharply improve 360° fidelity |
