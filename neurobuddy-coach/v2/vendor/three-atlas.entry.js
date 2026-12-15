// How v2/vendor/three-atlas.min.js is built (three r187, MIT): only the parts the 3D brain and 3D Body use.
//   npm i three@0.187.0 esbuild@0.25
//   npx esbuild three-atlas.entry.js --bundle --format=esm --minify --legal-comments=inline --outfile=three-atlas.min.js
// 2026-12-14: added tone mapping, the room environment, platform geometry, per-part state textures and mergeGeometries
// for the 3D Body (a port of Human Atlas's scene, MIT).
export {
  AmbientLight, Box3, BufferAttribute, BufferGeometry, Color, DirectionalLight, DoubleSide, Group, HemisphereLight,
  Mesh, MeshPhongMaterial, MeshStandardMaterial, PerspectiveCamera, Raycaster, SRGBColorSpace, Scene, Vector2, Vector3,
  WebGLRenderer, ACESFilmicToneMapping, PMREMGenerator,
  CircleGeometry, CylinderGeometry, RingGeometry, MeshBasicMaterial, DataTexture, FloatType, RGBAFormat, UnsignedByteType,
} from 'three';
export {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js';
export {RoomEnvironment} from 'three/examples/jsm/environments/RoomEnvironment.js';
export {mergeGeometries} from 'three/examples/jsm/utils/BufferGeometryUtils.js';
