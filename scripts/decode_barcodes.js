const fs = require("fs");
const path = require("path");
const jpeg = require("jpeg-js");
const { PNG } = require("pngjs");
const {
  BarcodeFormat,
  BinaryBitmap,
  DecodeHintType,
  GlobalHistogramBinarizer,
  HybridBinarizer,
  MultiFormatReader,
  RGBLuminanceSource,
} = require("@zxing/library");

const originalConsoleError = console.error;
console.error = (...args) => {
  const message = args.map((item) => String(item)).join(" ");
  if (message.includes("MultiFormatReader: non-ReaderException")) {
    return;
  }
  originalConsoleError(...args);
};

const manifestPath = process.argv[2];
const outputPath = process.argv[3];
if (!manifestPath || !outputPath) {
  throw new Error("usage: node decode_barcodes.js <manifest.json> <output.json>");
}

const files = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

function loadRgba(file) {
  const data = fs.readFileSync(file);
  const extension = path.extname(file).toLowerCase();
  if (extension === ".png") {
    const png = PNG.sync.read(data);
    return { width: png.width, height: png.height, rgba: png.data };
  }
  return jpeg.decode(data, {
    useTArray: true,
    formatAsRGBA: true,
    decodeMultiple: false,
  });
}

function toGray(rgba, width, height) {
  const gray = new Uint8ClampedArray(width * height);
  for (let index = 0, pixel = 0; index < gray.length; index += 1, pixel += 4) {
    const red = rgba[pixel];
    const green = rgba[pixel + 1];
    const blue = rgba[pixel + 2];
    gray[index] = (red * 77 + green * 150 + blue * 29) >> 8;
  }
  return gray;
}

function rotateGray(source, width, height, quarters) {
  if (quarters === 0) {
    return { gray: source, width, height };
  }
  if (quarters === 2) {
    const rotated = new Uint8ClampedArray(source.length);
    for (let index = 0; index < source.length; index += 1) {
      rotated[source.length - 1 - index] = source[index];
    }
    return { gray: rotated, width, height };
  }

  const rotatedWidth = height;
  const rotatedHeight = width;
  const rotated = new Uint8ClampedArray(source.length);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const value = source[y * width + x];
      if (quarters === 1) {
        rotated[x * rotatedWidth + (height - 1 - y)] = value;
      } else {
        rotated[(width - 1 - x) * rotatedWidth + y] = value;
      }
    }
  }
  return { gray: rotated, width: rotatedWidth, height: rotatedHeight };
}

const hints = new Map();
hints.set(DecodeHintType.TRY_HARDER, true);
hints.set(DecodeHintType.POSSIBLE_FORMATS, [
  BarcodeFormat.EAN_13,
  BarcodeFormat.EAN_8,
  BarcodeFormat.UPC_A,
  BarcodeFormat.UPC_E,
  BarcodeFormat.CODE_128,
  BarcodeFormat.CODE_39,
  BarcodeFormat.ITF,
]);

const results = [];
for (const file of files) {
  const entry = { image: file, status: "ok", detections: [] };
  try {
    const image = loadRgba(file);
    const originalGray = toGray(image.rgba, image.width, image.height);
    const binarizers = [HybridBinarizer, GlobalHistogramBinarizer];
    let found = false;

    outer: for (let quarters = 0; quarters < 4; quarters += 1) {
      const rotated = rotateGray(originalGray, image.width, image.height, quarters);
      for (const Binarizer of binarizers) {
        const source = new RGBLuminanceSource(rotated.gray, rotated.width, rotated.height);
        const bitmap = new BinaryBitmap(new Binarizer(source));
        const reader = new MultiFormatReader();
        try {
          const result = reader.decode(bitmap, hints);
          entry.detections.push({
            text: result.getText(),
            format: result.getBarcodeFormat(),
            rotation: quarters * 90,
          });
          found = true;
          break outer;
        } catch (error) {
          reader.reset();
        }
      }
    }
    if (!found) {
      entry.status = "no_barcode";
    }
  } catch (error) {
    entry.status = "error";
    entry.error = String(error && error.message ? error.message : error);
  }
  results.push(entry);
}

fs.writeFileSync(outputPath, JSON.stringify(results, null, 2), "utf8");
console.log(`decoded ${results.length} images, hits=${results.filter((item) => item.detections.length > 0).length}`);
