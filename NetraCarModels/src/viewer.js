import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js';
import { buildCar, disposeCar } from './carFactory.js';
import { MODELS, BRAND } from './models.js';

const stage = document.getElementById('stage');
const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
renderer.shadowMap.enabled = !new URLSearchParams(location.search).has('noshadow');
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
stage.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b0d10);
scene.fog = new THREE.Fog(0x0b0d10, 18, 45);
const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
scene.environmentIntensity = 0.9;

const camera = new THREE.PerspectiveCamera(32, window.innerWidth / window.innerHeight, 0.1, 200);
camera.position.set(6.2, 2.2, 6.4);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.target.set(0, 0.7, 0);
controls.maxPolarAngle = Math.PI * 0.49;
controls.minDistance = 3;
controls.maxDistance = 30;
controls.autoRotate = true;
controls.autoRotateSpeed = 0.8;

// Lighting
const key = new THREE.DirectionalLight(0xffffff, 2.2);
key.position.set(5, 9, 4);
key.castShadow = true;
key.shadow.mapSize.set(2048, 2048);
Object.assign(key.shadow.camera, { left: -8, right: 8, top: 8, bottom: -8, near: 1, far: 30 });
key.shadow.bias = -0.0005;
key.shadow.normalBias = 0.03;
scene.add(key);
scene.add(new THREE.HemisphereLight(0xcfe6ff, 0x1a1c20, 0.5));
const rim = new THREE.DirectionalLight(0x9fd8ff, 1.2);
rim.position.set(-6, 3, -5);
scene.add(rim);

// Floor: glossy dark disc with a soft light pool and shadow catcher
const floor = new THREE.Mesh(
  new THREE.CircleGeometry(40, 64),
  new THREE.MeshStandardMaterial({ color: 0x14171c, roughness: 0.55, metalness: 0.2 })
);
floor.rotation.x = -Math.PI / 2;
floor.receiveShadow = true;
scene.add(floor);
const ring = new THREE.Mesh(
  new THREE.RingGeometry(3.6, 3.66, 128),
  new THREE.MeshBasicMaterial({ color: 0x5fd0ff, transparent: true, opacity: 0.35 })
);
ring.rotation.x = -Math.PI / 2;
ring.position.y = 0.002;
scene.add(ring);

// State
const params = new URLSearchParams(location.search);
let current = null;
let currentSpec = null;
let lineupGroup = null;
let paint = null;

const $ = (id) => document.getElementById(id);

function showModel(spec, color) {
  clearScene();
  currentSpec = spec;
  paint = color ?? spec.paint;
  current = buildCar(spec, { paint });
  scene.add(current);
  ring.visible = true;
  controls.target.set(0, 0.65, 0);
  updatePanel();
  history.replaceState(null, '', `?model=${spec.id}`);
}

function clearScene() {
  if (current) { scene.remove(current); disposeCar(current); current = null; }
  if (lineupGroup) { scene.remove(lineupGroup); lineupGroup.children.forEach(disposeCar); lineupGroup = null; }
}

function showLineup() {
  clearScene();
  currentSpec = null;
  lineupGroup = new THREE.Group();
  const cols = 5;
  MODELS.forEach((spec, i) => {
    const car = buildCar(spec);
    const r = Math.floor(i / cols);
    const c = i % cols;
    car.position.set((r - 0.5) * 7, 0, (c - (cols - 1) / 2) * 3.6 + r * 1.2);
    car.rotation.y = -0.55;
    lineupGroup.add(car);
  });
  scene.add(lineupGroup);
  ring.visible = false;
  controls.target.set(0, 0.6, 0);
  camera.position.set(19, 9, 15);
  $('title').innerHTML = '<b>Line-up</b>';
  $('tagline').textContent = `${MODELS.length} original designs across every segment`;
  document.querySelectorAll('#lineup button').forEach((b) => b.classList.remove('active'));
  $('segment').textContent = BRAND;
  $('dl').innerHTML = MODELS.map((m) => `<dt>${m.name}</dt><dd>${m.segment}</dd>`).join('');
  $('swatches').innerHTML = '';
  history.replaceState(null, '', '?view=lineup');
}

function updatePanel() {
  const s = currentSpec;
  $('title').innerHTML = `<b>${s.name}</b>`;
  $('tagline').textContent = s.tagline;
  $('segment').textContent = s.segment;
  const mm = (v) => `${Math.round(v * 1000).toLocaleString()} mm`;
  const height = Math.max(...s.roof.map((p) => p[1]));
  const rows = [
    ['Length', mm(s.length)], ['Width', mm(s.width)], ['Height', mm(height)], ['Wheelbase', mm(s.wheelbase)],
    ['Ground clearance', mm(s.clearance)], ['Powertrain', s.powertrain], ['Output', s.concept.power],
    ['Performance', s.concept.accel], ['Efficiency', s.concept.range],
  ];
  $('dl').innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('');
  $('swatches').innerHTML = '';
  for (const c of s.palette) {
    const b = document.createElement('button');
    b.style.background = c;
    b.title = c;
    if (c === paint) b.classList.add('active');
    b.onclick = () => showModel(s, c);
    $('swatches').appendChild(b);
  }
  document.querySelectorAll('#lineup button').forEach((b) => b.classList.toggle('active', b.dataset.id === s.id));
}

// Line-up nav
for (const spec of MODELS) {
  const b = document.createElement('button');
  b.dataset.id = spec.id;
  b.innerHTML = `${spec.name}<small>${spec.segment}</small>`;
  b.onclick = () => showModel(spec);
  $('lineup').appendChild(b);
}

$('spin').onclick = () => {
  controls.autoRotate = !controls.autoRotate;
  $('spin').textContent = `Auto-rotate: ${controls.autoRotate ? 'on' : 'off'}`;
};
$('showroom').onclick = showLineup;
$('export').onclick = () => {
  const target = current ?? lineupGroup;
  const name = currentSpec ? `NetraInno_HyperDrive_${currentSpec.name}` : 'NetraInno_HyperDrive_Lineup';
  new GLTFExporter().parse(target, (glb) => download(new Blob([glb], { type: 'model/gltf-binary' }), `${name}.glb`), console.error, { binary: true });
};
$('shot').onclick = () => {
  renderer.render(scene, camera);
  renderer.domElement.toBlob((b) => download(b, `${currentSpec ? currentSpec.name : 'Lineup'}.png`));
};
function download(blob, filename) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// Initial view (URL: ?model=agni, ?view=lineup, &cam=x,y,z, &still=1 for renders)
if (params.get('view') === 'lineup') showLineup();
else showModel(MODELS.find((m) => m.id === params.get('model')) ?? MODELS[MODELS.length - 1]);
if (params.get('cam')) camera.position.fromArray(params.get('cam').split(',').map(Number));
if (params.get('still')) { controls.autoRotate = false; document.body.classList.add('still'); }

function frame() {
  controls.update();
  renderer.render(scene, camera);
}
window.__netra = { frame, camera, controls, scene };
if (!params.get('still')) renderer.setAnimationLoop(frame);
else frame();
