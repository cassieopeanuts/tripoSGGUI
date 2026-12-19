# Nano Banana → TripoSG Image-to-3D Prompt Guide

A universal prompting specification for generating **front + back reference images** (e.g., in Gemini / Nano Banana) that reconstruct cleanly in **TripoSG Studio** — giving you watertight 3D geometry **and** sharp front/back planar UV atlas projection with minimal cleanup.

---

## The 7 Universal Rules

Every rule below maps directly to a concrete failure mode in single-image 3D reconstruction (`TripoSG`) and automated white-background cutout + planar front/back texture baking (`TripoSG Studio`):

| # | Rule | Why It Matters |
|---|------|----------------|
| **1** | **Pure orthographic camera** (`0°` pitch, `0°` yaw, zero perspective tilt) | Perspective distortion makes feet drift apart, heads inflate, and front/back silhouettes fail to line up on the UV plane. |
| **2** | **Pure solid flat `#FFFFFF` background, zero cast shadow** | TripoSG Studio runs a border flood-fill alpha cutout that cleanly strips pure `#FFFFFF` *while preserving bright white/ivory highlights inside the subject* (and avoids `rembg` eating pale robes or bone). Floor shadows become phantom blobs. |
| **3** | **Flat, even diffuse "albedo-first" lighting** | No dramatic side-lighting, rim light, bloom, glow, fog, or vignette. Any strong cast shadow gets baked permanently into the 3D texture, fighting your game engine's real-time lighting. Shade crevices only with subtle hand-painted ambient occlusion / grime. |
| **4** | **Symmetrical A-pose with clear silhouette gaps** | Arms angled out ~`30°` away from the torso, feet shoulder-width apart and flat on one horizontal ground line. Touching arms/cloaks fuse into the torso during marching cubes reconstruction. |
| **5** | **Chunky, solid, connected low-poly forms** | Avoid floating particles, magic orbs, sparks, smoke, paper-thin ribbons, delicate chains, feathers, and wire-thin splayed fingers. Keep weapons, staves, shields, and lanterns **separate** as standalone prop generations so they don't fuse into the character mesh. |
| **6** | **Full subject centered with `10–15%` white margin** | Never crop hats, boots, fingertips, or robe hems. Both the front and back views need breathing room on all four sides so the bounding-box projection maps match vertically. |
| **7** | **Strict Front → Back alignment (same chat session)** | Always generate the back view as **Turn 2** referencing Turn 1's image. Keep identical height, head/waist/hem/boot vertical landmarks, and **explicitly mirror left/right asymmetric props** from the viewer's perspective (e.g., a pouch on the character's right hip sits on the *viewer's left* in the front view, and on the *viewer's right* in the back view). |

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

### 3. Standalone Prop / Weapon / Item

```text
Orthographic straight-on front view of a single [PROP NAME], centered upright with a 15% margin on all four sides. Pure solid flat #FFFFFF white background, zero floor plane, zero cast shadow, zero glow, zero smoke, zero floating particles, zero hands holding it, zero text. Chunky, thick, solid silhouette built for low-poly 3D image-to-3D reconstruction (avoid paper-thin blades or hair-thin rings). [STYLE/PALETTE]. Flat, even diffuse albedo-first lighting with subtle hand-painted wear and crevice darkening only.
```

---

## Quick Troubleshooting

| Symptom in TripoSG Studio | Root Cause | Prompt / Input Fix |
|---------------------------|------------|--------------------|
| White halo or eaten edges around the model | Off-white `#F2F2F2` background, floor shadow, or soft glow | Re-prompt with *"pure solid flat `#FFFFFF` background, zero cast shadow, zero glow, hard crisp outer silhouette"* |
| Arms or cloak fused into the torso | Narrow stance or hanging sleeves touching the hips | Increase pose separation: *"30–35 degree A-pose, clear white space between arms, sleeves, and torso"* |
| Snapped/missing thin parts or floating noise blobs | Sparks, orbs, chains, thin feathers, or long wooden staves | Remove all VFX and thin attachments; generate weapons/staves as standalone props |
| Back texture seams / belt doesn't match side-to-side | Turn 2 wasn't mirrored from viewer's left/right, or camera pitched | Explicitly list mirrored viewer-side positions in Turn 2 and insist on identical vertical landmark heights |
| Muddy dark side baked onto the character | Dramatic moody lighting / rim light in source image | Emphasize *"flat, even diffuse albedo-first lighting, zero directional shadows, zero rim light"* |
| Face or belt slightly shifted vertically on back | Front/back images have different margins or zoom | Pad/crop both PNGs to identical bounding-box height before clicking **Generate** or **Rebake** |
| Only have a front image? | Optional back slot left empty | TripoSG Studio works fine with front-only (mirrors front atlas), though a matched back image prevents a "face on the back of the head" |
