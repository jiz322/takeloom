import OBSWebSocket from 'obs-websocket-js';
import { readFileSync, writeFileSync, copyFileSync, existsSync, constants, statSync } from 'node:fs';
import { dirname, join, extname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const repo = dirname(__dirname);
const project = process.argv[2];
if (!project || !/^[\p{L}\p{N}_-][\p{L}\p{N}_. -]*$/u.test(project) || /[ .]$/.test(project)) {
  console.error('Usage: node shoot/rename.js <project>');
  process.exit(1);
}
const configFile = resolve(repo, process.env.TAKELOOM_CONFIG || 'config.local.json');
const settings = existsSync(configFile) ? JSON.parse(readFileSync(configFile, 'utf8').replace(/^\uFEFF/, '')) : {};
const archive = (settings.archive || 'media').replace(/^~(?=[/\\])/, () => process.env.HOME || process.env.USERPROFILE);
const outputDir = resolve(repo, archive, project);
if (!existsSync(outputDir) || !statSync(outputDir).isDirectory()) {
  console.error('Create the project first. Missing directory:', outputDir);
  process.exit(1);
}
const url = 'ws://127.0.0.1:4455';
const obs = new OBSWebSocket();
let currentScene = 'Unknown';
let recordingScene = 'Unknown';
let recordingStart = null;   // Date the recording started: the file is named after it
let sceneLog = [];           // scene switches during the recording, seconds from its start
let reconnectTimer = null;

function timestamp(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}_${p(d.getHours())}-${p(d.getMinutes())}-${p(d.getSeconds())}`;
}

function safeName(name) {
  return name.replace(/[<>:"/\\|?*]/g, '_').trim() || 'Unknown';
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  console.log('[...] Reconnecting in 5s');
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, 5000);
}

async function connect() {
  try {
    await obs.connect(url, process.env.OBS_PASSWORD || undefined);
    console.log(`[OK] Connected to OBS (${url})`);
    const { currentProgramSceneName } = await obs.call('GetCurrentProgramScene');
    currentScene = currentProgramSceneName;
    console.log(`[OK] Current scene: ${currentScene}`);
    console.log(`[OK] Output dir: ${outputDir}`);
  } catch (err) {
    console.error(`[ERR] ${err.message}`);
    scheduleReconnect();
  }
}

obs.on('CurrentProgramSceneChanged', ({ sceneName }) => {
  currentScene = sceneName;
  if (recordingStart) {
    const t = Math.round((Date.now() - recordingStart.getTime()) / 100) / 10;
    sceneLog.push({ t, scene: sceneName });
    console.log(`[REC] Scene -> ${sceneName} at ${t}s`);
  }
});

obs.on('RecordStateChanged', ({ outputState, outputPath }) => {
  if (outputState === 'OBS_WEBSOCKET_OUTPUT_STARTED') {
    recordingScene = currentScene;
    recordingStart = new Date();
    sceneLog = [{ t: 0, scene: currentScene }];
    console.log(`[REC] Start — scene: ${recordingScene}`);
  }
  if (outputState === 'OBS_WEBSOCKET_OUTPUT_STOPPED' && outputPath) {
    const started = recordingStart || new Date();
    const switches = sceneLog;
    recordingStart = null;
    if (!existsSync(outputPath)) {
      console.log('[REC] Stop — file not found');
      return;
    }
    const newName = `${safeName(recordingScene)}_${timestamp(started)}${extname(outputPath)}`;
    const newPath = join(outputDir, newName);
    try {
      // Keep the OBS original. Never overwrite a recording with the same timestamp.
      copyFileSync(outputPath, newPath, constants.COPYFILE_EXCL);
      console.log(`[REC] Saved: ${newPath}`);
      if (switches.length > 1) {
        // the scene changed mid-recording: the file name only tells the first one, this tells the rest
        const side = newPath.slice(0, -extname(newPath).length) + '.scenes.json';
        writeFileSync(side, JSON.stringify(switches, null, 1) + '\n', { flag: 'wx' });
        console.log(`[REC] Scene switches: ${side}`);
      }
    } catch (err) {
      console.error(`[ERR] Copy failed: ${err.message}`);
    }
  }
});

obs.on('ConnectionClosed', () => {
  scheduleReconnect();
});

console.log('OBS recording copy helper started');
connect();
