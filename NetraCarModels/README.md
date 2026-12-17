# NetraInno HyperDrive — NetraCarModels

Original 3D concept cars for every vehicle segment, generated procedurally with
[Three.js](https://threejs.org). Every body is lofted from a handful of numbers
(dimensions, side profiles, styling flags) in [`src/models.js`](src/models.js),
so the designs are NetraInno's own and easy to tweak or extend.

![Line-up](docs/renders/lineup.png)

## The line-up

| Model | Segment | Concept powertrain | Render |
|---|---|---|---|
| **Bindu** | City car (A) | 48 V mild-hybrid 1.0 L, 75 kW | [front](docs/renders/bindu.png) · [rear](docs/renders/bindu-rear.png) · [side](docs/renders/bindu-side.png) |
| **Kiran** | Hatchback (B/C) | 1.5 L turbo, 118 kW | [front](docs/renders/kiran.png) · [rear](docs/renders/kiran-rear.png) · [side](docs/renders/kiran-side.png) |
| **Vayu** | Executive sedan (D) | 2.0 L hybrid, 165 kW, e-AWD | [front](docs/renders/vayu.png) · [rear](docs/renders/vayu-rear.png) · [side](docs/renders/vayu-side.png) |
| **Yatra** | Estate / touring wagon | 2.0 L plug-in hybrid, 190 kW | [front](docs/renders/yatra.png) · [rear](docs/renders/yatra-rear.png) · [side](docs/renders/yatra-side.png) |
| **Tejas** | Grand tourer coupe | 3.0 L V6 hybrid, 370 kW | [front](docs/renders/tejas.png) · [rear](docs/renders/tejas-rear.png) · [side](docs/renders/tejas-side.png) |
| **Shikhar** | Full-size SUV | 3.0 L diesel MHEV, 220 kW, 4x4 | [front](docs/renders/shikhar.png) · [rear](docs/renders/shikhar-rear.png) · [side](docs/renders/shikhar-side.png) |
| **Vidyut** | Electric crossover (EV) | Dual-motor, 300 kW, 92 kWh | [front](docs/renders/vidyut.png) · [rear](docs/renders/vidyut-rear.png) · [side](docs/renders/vidyut-side.png) |
| **Sangam** | MPV / people mover | 2.5 L strong hybrid, 180 kW | [front](docs/renders/sangam.png) · [rear](docs/renders/sangam-rear.png) · [side](docs/renders/sangam-side.png) |
| **Prithvi** | Pickup truck | 2.8 L diesel, 160 kW, 4x4 | [front](docs/renders/prithvi.png) · [rear](docs/renders/prithvi-rear.png) · [side](docs/renders/prithvi-side.png) |
| **Agni** | Hypercar | Quad-motor + V8 range booster, 1,200 kW | [front](docs/renders/agni.png) · [rear](docs/renders/agni-rear.png) · [side](docs/renders/agni-side.png) |

Performance figures are concept targets, not engineering data.

### Brand signatures
- **Netra Eye lighting**: a full-width LED light bar with eye-shaped lamps at each end, front and rear.
- **Netra emblem**: an almond "eye" ring with a glowing pupil, on the nose, tail and wheel centre caps.
- Floating gloss-black roofs on the sportier models, matte cladding on SUVs, pickups and crossovers.

## View the models

The viewer is a static page with Three.js vendored in `vendor/`, so no build step and no internet are needed.
Serve the folder with any static server and open it in a browser:

```bash
cd NetraCarModels
npx http-server -c-1 -p 8080 .      # or: python -m http.server 8080
# open http://localhost:8080/?model=agni   (or ?view=lineup)
```

In the viewer you can orbit, switch models, change paint colour, show the whole line-up, download the
current model as `.glb`, and save a screenshot.

## Ready-made 3D files

`models/` holds a binary glTF 2.0 file for every car (`NetraInno_HyperDrive_<Name>.glb`), usable in Blender,
Unity, Unreal, Windows 3D Viewer, or any glTF viewer. Parts are named (`BodyShell`, `Glass`, `Wheel_F_L`,
`NetraEyeLightBar`, ...) and materials are PBR with clearcoat paint and emissive lights.

## Regenerate

```bash
npm install
npm run export                      # rebuild models/*.glb
CHROME_PATH=/path/to/chromium npm run render   # rebuild docs/renders/*.png (CHROME_PATH optional)
```

## Add a new design

Copy an entry in `src/models.js` and change it:
- `length`, `width`, `wheelbase`, `frontOverhang`, `clearance`, `wheelRadius`, `tyreWidth`
- `lowerTop`: side profile of bonnet, beltline and boot as `[t, height]` points (t = 0 front bumper, 1 rear)
- `roof`: side profile of the glasshouse from the windscreen base to the rear glass
- styling flags: `boxiness`, `fenderRise`, `rimStyle` (`spoke5`, `spoke10`, `twin`, `turbine`, `aero`, `offroad`),
  `cladding`, `roofRails`, `wing`, `bedCover`, `hoodScoop`, `grille`, `lights`, `palette`

## Layout

```
index.html            viewer page
src/carFactory.js     procedural body, glass, wheels, lights and details
src/models.js         the NetraInno HyperDrive line-up
src/viewer.js         viewer logic
tools/export-glb.mjs  writes models/*.glb
tools/render.mjs      writes docs/renders/*.png with headless Chromium
vendor/three/         Three.js r187 (MIT, see vendor/three/LICENSE)
```
