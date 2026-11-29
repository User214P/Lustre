// Lustre segmentation worker — U²-Net / IS-Net, rembg-compatible preprocessing.
// usage: node remove.js <input> <output> [model.onnx]

const fs = require("fs");
const path = require("path");
const sharp = require("sharp");
const ort = require("onnxruntime-node");

ort.env.logLevel = "error";

const MEAN_U2 = [0.485, 0.456, 0.406];
const STD_U2 = [0.229, 0.224, 0.225];
const MEAN_IS = [0.5, 0.5, 0.5];
const STD_IS = [1.0, 1.0, 1.0];

const sessions = new Map();

async function getSession(modelPath) {
  const resolvedPath = path.resolve(modelPath);
  if (!sessions.has(resolvedPath)) {
    const isnet = /isnet/i.test(path.basename(resolvedPath));
    const config = isnet
      ? { size: 1024, mean: MEAN_IS, std: STD_IS }
      : { size: 320, mean: MEAN_U2, std: STD_U2 };
    const session = await ort.InferenceSession.create(resolvedPath, {
      graphOptimizationLevel: "all",
      executionProviders: ["cpu"],
    });
    sessions.set(resolvedPath, { session, config });
  }
  return sessions.get(resolvedPath);
}

async function removeBackground(inputPath, outputPath, modelPath) {
  const meta = await sharp(inputPath).metadata();
  if (!meta.width || !meta.height) {
    throw new Error("Input image has invalid dimensions");
  }
  const loaded = await getSession(modelPath);
  const sess = loaded.session;
  const { size: SIZE, mean: MEAN, std: STD } = loaded.config;

  // Composite transparent source pixels onto a neutral background before
  // inference. Hidden RGB values in fully-transparent pixels are arbitrary and
  // can otherwise confuse the segmentation model. The original alpha is
  // retained in the final output below.
  const { data } = await sharp(inputPath)
    .flatten({ background: { r: 255, g: 255, b: 255 } })
    .resize(SIZE, SIZE, { fit: "fill" })
    .removeAlpha()
    .raw()
    .toBuffer({ resolveWithObject: true });

  // Sharp returns 8-bit channel values. Normalise against the fixed 255
  // range so dark or low-contrast images are not artificially brightened.
  // NHWC -> NCHW, normalized
  const input = new Float32Array(1 * 3 * SIZE * SIZE);
  const plane = SIZE * SIZE;
  for (let y = 0; y < SIZE; y++) {
    for (let x = 0; x < SIZE; x++) {
      const src = (y * SIZE + x) * 3;
      const dst = y * SIZE + x;
      for (let c = 0; c < 3; c++) {
        input[c * plane + dst] = (data[src + c] / 255.0 - MEAN[c]) / STD[c];
      }
    }
  }

  const tensor = new ort.Tensor("float32", input, [1, 3, SIZE, SIZE]);
  const out = await sess.run({ [sess.inputNames[0]]: tensor });
  const pred = out[sess.outputNames[0]].data;
  if (pred.length !== SIZE * SIZE) {
    throw new Error(`Unexpected model output size: ${pred.length}`);
  }

  let mn = Infinity, mx = -Infinity;
  for (let i = 0; i < pred.length; i++) {
    if (pred[i] < mn) mn = pred[i];
    if (pred[i] > mx) mx = pred[i];
  }
  const span = mx - mn || 1;
  const mask = Buffer.alloc(SIZE * SIZE);
  for (let i = 0; i < mask.length; i++) {
    let v = (pred[i] - mn) / span;
    v = Math.max(0, Math.min(1, v));
    // tiny S-curve keeps confident subject/background crisp while
    // preserving soft hair and fur edges
    v = v * v * (3 - 2 * v);
    mask[i] = Math.round(v * 255);
  }

  // build an RGBA image whose alpha carries the cutout mask
  const rgbaMask = Buffer.alloc(SIZE * SIZE * 4);
  for (let i = 0; i < SIZE * SIZE; i++) {
    rgbaMask[i * 4] = 255;
    rgbaMask[i * 4 + 1] = 255;
    rgbaMask[i * 4 + 2] = 255;
    rgbaMask[i * 4 + 3] = mask[i];
  }
  const maskFull = await sharp(rgbaMask, {
    raw: { width: SIZE, height: SIZE, channels: 4 },
  })
    .resize(meta.width, meta.height, { kernel: "lanczos3" })
    .png()
    .toBuffer();

  const outputDir = path.dirname(path.resolve(outputPath));
  fs.mkdirSync(outputDir, { recursive: true });
  const temporaryOutput = path.join(
    outputDir, `.lustre-${process.pid}-${Date.now()}.tmp.png`
  );
  try {
    await sharp(inputPath)
      .ensureAlpha()
      .composite([{ input: maskFull, blend: "dest-in" }])
      .png()
      .toFile(temporaryOutput);
    fs.rmSync(outputPath, { force: true });
    fs.renameSync(temporaryOutput, outputPath);
  } catch (error) {
    fs.rmSync(temporaryOutput, { force: true });
    throw error;
  }

  return { width: meta.width, height: meta.height, model: path.basename(modelPath) };
}

(async () => {
  const [input, output, modelArg] = process.argv.slice(2);
  if (!input || !output) {
    console.error("usage: node remove.js <input> <output> [model]");
    process.exit(2);
  }
  const modelPath = modelArg || path.join(__dirname, "u2net.onnx");
  if (!fs.existsSync(modelPath)) {
    console.error("model not found: " + modelPath);
    process.exit(2);
  }
  try {
    const r = await removeBackground(input, output, modelPath);
    console.log(JSON.stringify({ ok: true, ...r }));
  } catch (e) {
    console.error(String(e && e.stack ? e.stack : e));
    process.exit(1);
  }
})();
